"""Run the research agent against the evaluation dataset."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from app.core import config  # also loads .env
from app.agents.research.routing import MAX_RESEARCH_ATTEMPTS
from evals import dataset as ds
from evals.credentials import eval_api_key, use_eval_key
from evals.evaluators import JUDGE_EVALUATORS, ROW_EVALUATORS, SUMMARY_EVALUATORS
from evals.judge import is_self_judging, judge_model_name, judge_provider
from evals.report import aggregate, check_thresholds, collect, load_thresholds, render_markdown
from evals.target import run_agent

RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_EVAL_PROJECT = "research-agent-evals"
# LangChain reads both the current and the legacy spellings, so both are set together.
_TRACING_VARS = ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2")
_PROJECT_VARS = ("LANGSMITH_PROJECT", "LANGCHAIN_PROJECT")


def configure_eval_environment(online: bool, project: str) -> None:
    """Decide explicitly where evaluation traces go, whatever `.env` says."""
    for name in _TRACING_VARS:
        os.environ[name] = "true" if online else "false"
    if online:
        for name in _PROJECT_VARS:
            os.environ[name] = project


def _git_sha() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5, check=True,
            cwd=Path(__file__).resolve().parent,
        ).stdout.strip() or None
    except Exception:  # noqa: BLE001 - not a git checkout
        return None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", default=str(ds.DEFAULT_DATA_FILE), help="JSONL dataset file")
    p.add_argument("--dataset-name", default=ds.DEFAULT_DATASET_NAME, help="LangSmith dataset name")
    p.add_argument("--variant", default="baseline", help="label for this configuration; used in the experiment name")
    p.add_argument("--categories", nargs="*", help="only these categories (chat factual comparison followup adversarial ...)")
    p.add_argument("--limit", type=int, help="first N examples after filtering (cheap smoke runs)")
    p.add_argument("--max-concurrency", type=int, default=2, help="parallel examples (mind provider rate limits)")
    p.add_argument("--repetitions", type=int, default=1, help="run each example N times to measure variance")
    p.add_argument("--judge", action="store_true", help="add the LLM-as-judge evaluators (extra model calls)")
    p.add_argument("--offline", action="store_true",
                   help="do not upload anything to LangSmith (the agent still calls Gemini and Tavily, so it still costs API usage)")
    p.add_argument("--project", default=DEFAULT_EVAL_PROJECT, help="LangSmith project for evaluation traces (kept apart from production)")
    p.add_argument("--no-sync", action="store_true", help="skip syncing the dataset file to LangSmith first")
    p.add_argument("--thresholds", help="JSON of metric minimums; exit code 1 if any is missed")
    p.add_argument("--out", default=str(RESULTS_DIR), help="directory for results JSON and latest.md")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    examples = ds.select(ds.load_examples(args.data), args.categories, args.limit)
    if not examples:
        print("No examples match the selection.", file=sys.stderr)
        return 2

    # Research is always the Deep Agent pipeline, so the evaluation needs it (and uses far more tokens than a plain chat run).
    from app.agents.research.deep.engine import deep_engine_available

    if not deep_engine_available():
        print("The evaluation needs the `deepagents` package and DEEP_RESEARCH_ENABLED not set to false; "
              "refusing to run, because no research would happen.", file=sys.stderr)
        return 2

    online = not args.offline
    use_eval_key()
    if online and not eval_api_key():
        print("No LangSmith key (LANGSMITH_EVAL_API_KEY or LANGSMITH_API_KEY) is set; running --offline (nothing is uploaded).", file=sys.stderr)
        online = False

    from langsmith import Client, evaluate, schemas

    from app.observability import configure_tracing

    configure_eval_environment(online, args.project)
    configure_tracing()

    evaluators = list(ROW_EVALUATORS) + (list(JUDGE_EVALUATORS) if args.judge else [])
    metadata = {
        "variant": args.variant,
        "git_sha": _git_sha(),
        "dataset_file": Path(args.data).name,
        "main_model": config.GEMINI_MODEL,
        "light_model": config.GEMINI_LIGHT_MODEL,
        "reviewer_model": os.getenv("GEMINI_REVIEWER_MODEL") or config.GEMINI_MODEL,
        "research_max_attempts": MAX_RESEARCH_ATTEMPTS,
        "research_engine": "deep",
        "judge": f"{judge_provider()}/{judge_model_name()}" if args.judge else None,
        "judge_self": True if args.judge and is_self_judging(
            {config.GEMINI_MODEL, config.GEMINI_LIGHT_MODEL, os.getenv("GEMINI_REVIEWER_MODEL") or config.GEMINI_MODEL}
        ) else None,
    }
    metadata = {k: v for k, v in metadata.items() if v is not None}
    if metadata.get("judge_self"):
        print("Warning: the judge model is the same model that writes the answers; judge scores will be optimistic. "
              "Set EVAL_JUDGE_MODEL (or EVAL_JUDGE_PROVIDER=groq) to a different model.", file=sys.stderr)

    if online:
        client = Client()
        try:
            if not args.no_sync:
                report = ds.sync_dataset(client, args.dataset_name, ds.load_examples(args.data))
                print(f"Synced dataset '{args.dataset_name}': {report}.")
            ids = [ds.example_id(e["key"]) for e in examples]
            data = list(client.list_examples(dataset_name=args.dataset_name, example_ids=ids))
        except Exception as exc:  # noqa: BLE001 - turn a wall of SDK traceback into an actionable message
            from app.observability.feedback import permission_hint

            hint = permission_hint(exc) or "check LANGSMITH_EVAL_API_KEY / LANGSMITH_API_KEY, LANGSMITH_ENDPOINT (EU accounts) and your network"
            print(f"Could not prepare the LangSmith dataset: {type(exc).__name__}: {str(exc)[:200]}\n  -> {hint}", file=sys.stderr)
            return 3
    else:
        client = None
        dataset_id, now = uuid.uuid4(), dt.datetime.now(dt.timezone.utc)
        data = [
            schemas.Example(
                id=ds.example_id(e["key"]), dataset_id=dataset_id, created_at=now,
                inputs=e["inputs"], outputs=e["reference"], metadata={"key": e["key"], "category": e["category"]},
            )
            for e in examples
        ]

    print(f"Running {len(examples)} examples ({'LangSmith' if online else 'offline'}), variant '{args.variant}'…")
    results = evaluate(
        run_agent,
        data=data,
        evaluators=evaluators,
        summary_evaluators=list(SUMMARY_EVALUATORS) if online else None,
        experiment_prefix=f"agent-{args.variant}",
        description=f"Research agent evaluation, variant {args.variant}",
        metadata=metadata,
        max_concurrency=args.max_concurrency,
        num_repetitions=args.repetitions,
        client=client,
        upload_results=online,
    )

    rows = collect(results)
    agg = aggregate(rows)
    meta = {
        **metadata,
        "dataset": args.dataset_name,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }
    markdown = render_markdown(agg, meta)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    (out / f"{stamp}-{args.variant}.json").write_text(
        json.dumps({"meta": meta, "aggregate": agg, "rows": rows}, indent=2, default=str), encoding="utf-8"
    )
    (out / "latest.md").write_text(markdown, encoding="utf-8")
    print("\n" + markdown)
    print(f"Saved {out / 'latest.md'}")
    if online:
        print(f"Experiment: {results.experiment_name}  (open the '{args.dataset_name}' dataset in LangSmith to compare runs)")

    if args.thresholds:
        failures = check_thresholds(agg, load_thresholds(args.thresholds))
        if failures:
            print("\nQUALITY GATE FAILED:\n  " + "\n  ".join(failures), file=sys.stderr)
            return 1
        print("\nQuality gate passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
