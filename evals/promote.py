"""Turn a real production trace into a regression example: the production → evaluation loop."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from evals import dataset as ds

DEFAULT_PROJECT = "research-agent"
_CURRENT_MESSAGE = re.compile(r"Current user message:\s*\n(.*)\Z", re.DOTALL)
_NON_SLUG = re.compile(r"[^a-z0-9]+")


def _text_of(message: Any) -> tuple[str, str]:
    """(role, text) of a LangChain message in any of the shapes LangSmith stores it in."""
    if not isinstance(message, dict):
        return "", str(message)
    data = message["kwargs"] if isinstance(message.get("kwargs"), dict) else message
    ids = message.get("id")
    role = data.get("type") or data.get("role") or (ids[-1] if isinstance(ids, list) and ids else "")
    content = data.get("content", "")
    if isinstance(content, list):
        content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return str(role).lower(), str(content)


def extract_query(inputs: dict[str, Any]) -> tuple[str, str]:
    """Pull (user query, conversation context) out of a root run's inputs."""
    if str(inputs.get("topic") or "").strip():
        return str(inputs["topic"]).strip(), str(inputs.get("conversation_context") or "").strip()

    messages = inputs.get("messages") or []
    while messages and isinstance(messages[0], list):  # LLM runs nest messages one level deeper
        messages = messages[0]
    humans = [text for role, text in map(_text_of, messages) if "human" in role or role == "user"]
    if not humans:
        raise ValueError("Could not find a user message in this run's inputs; is it a root request run?")
    text = humans[-1].strip()
    match = _CURRENT_MESSAGE.search(text)
    if match:
        prefix = text[: match.start()].strip()
        # Drop the one-line "Conversation memory and recent history (...):" header; keep the transcript itself.
        context = prefix.split("\n", 1)[1].strip() if prefix.startswith("Conversation memory") and "\n" in prefix else prefix
        return match.group(1).strip(), context
    return text, ""


def route_of(run: Any) -> str | None:
    for tag in getattr(run, "tags", None) or []:
        if str(tag).startswith("route:"):
            return str(tag).split(":", 1)[1]
    if "research_agent.chat" in str(getattr(run, "name", "")):
        return "chat"
    return None


def make_key(query: str, run_id: str) -> str:
    slug = _NON_SLUG.sub("-", query.lower()).strip("-")[:32].strip("-")
    return f"prod-{slug or 'request'}-{str(run_id)[:6]}"


def build_example(
    run: Any, *, key: str | None = None, category: str = "production",
    expected_route: str | None = None, notes: str = "",
) -> dict[str, Any]:
    """A dataset row for ``run``. ``expected_route`` defaults to the route the agent actually took."""
    query, context = extract_query(getattr(run, "inputs", None) or {})
    route = expected_route or route_of(run) or "any"
    if route not in ds.VALID_ROUTES:
        raise ValueError(f"expected route must be one of {sorted(ds.VALID_ROUTES)}")
    inputs: dict[str, Any] = {"query": query}
    if context:
        inputs["conversation_context"] = context
    reference: dict[str, Any] = {"expected_route": route}
    if notes.strip():
        reference["notes"] = notes.strip()
    return {"key": key or make_key(query, str(run.id)), "category": category, "inputs": inputs, "reference": reference}


def append_example(path: Path | str, row: dict[str, Any]) -> None:
    """Append ``row`` to the JSONL file only if the whole file still validates afterwards."""
    path = Path(path)
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    separator = "" if not original or original.endswith("\n") else "\n"
    path.write_text(original + separator + json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        ds.load_examples(path)
    except ValueError:
        path.write_text(original, encoding="utf-8")  # never leave a broken dataset behind
        raise


DOWNVOTED_FILTER = 'and(eq(feedback_key, "user_score"), eq(feedback_score, 0))'


def list_downvoted(client: Any, project: str, limit: int) -> list[Any]:
    return list(client.list_runs(project_name=project, is_root=True, filter=DOWNVOTED_FILTER, limit=limit))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_id", nargs="?", help="the request_id of the production run to promote")
    p.add_argument("--list-downvoted", action="store_true", help="list recent runs users rated thumbs-down")
    p.add_argument("--project", default=DEFAULT_PROJECT, help="LangSmith project holding production traces")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--key", help="stable example key (default: derived from the query)")
    p.add_argument("--category", default="production")
    p.add_argument("--expected-route", choices=sorted(ds.VALID_ROUTES), help="default: the route the agent took")
    p.add_argument("--notes", default="", help="what a good answer must do; the LLM judge reads this")
    p.add_argument("--data", default=str(ds.DEFAULT_DATA_FILE))
    p.add_argument("--dry-run", action="store_true", help="print the row instead of appending it")
    return p


def main(argv: list[str] | None = None, client: Any | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.run_id and not args.list_downvoted:
        build_parser().print_usage(sys.stderr)
        return 2
    if client is None:
        from app.core import config  # noqa: F401  (loads .env)
        from langsmith import Client

        from evals.credentials import use_eval_key

        use_eval_key()  # reading production runs needs more than the server's tracing key

        client = Client()

    if args.list_downvoted:
        runs = list_downvoted(client, args.project, args.limit)
        if not runs:
            print("No thumbs-down runs found.")
        for run in runs:
            try:
                query = extract_query(run.inputs or {})[0]
            except ValueError:
                query = "(query not found)"
            print(f"{run.id}  {query[:100]}")
        return 0

    row = build_example(
        client.read_run(args.run_id), key=args.key, category=args.category,
        expected_route=args.expected_route, notes=args.notes,
    )
    if args.dry_run:
        print(json.dumps(row, indent=2, ensure_ascii=False))
        return 0
    append_example(args.data, row)
    print(f"Added '{row['key']}' to {args.data}. Review the row, add must_mention / min_sources checks if useful, then commit it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
