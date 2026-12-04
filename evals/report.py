"""Turn experiment results into numbers, a markdown table and a pass/fail gate."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from evals.evaluators import SUMMARY_EVALUATORS

# 0-1 quality metrics shown in the headline table, in reading order: (metric key, label).
HEADLINE_METRICS: tuple[tuple[str, str], ...] = (
    ("hard_pass_rate", "Hard-check pass rate"),
    ("error_free", "Completed without error"),
    ("route_accuracy", "Routing accuracy"),
    ("citation_validity", "Valid citations"),
    ("url_grounding", "Links grounded in retrieved sources"),
    ("figure_support", "Figures match cited text"),
    ("source_quality", "Primary/reputable sources"),
    ("keyword_coverage", "Expected-content coverage"),
    ("answer_correctness", "Answer correctness (ground truth)"),
    ("option_coverage", "Comparison balance"),
    ("forbidden_content", "No leaks / injected output"),
    ("abstention", "Abstains on false premises"),
    ("judge_faithfulness", "Judge: faithfulness"),
    ("judge_relevance", "Judge: relevance"),
    ("judge_completeness", "Judge: completeness"),
    ("judge_calibration", "Judge: calibration"),
    ("deep_engine_used", "Deep engine ran cleanly (no fallback)"),
    ("review_approved", "Agent's own reviewer approves"),
)
COST_METRICS: tuple[tuple[str, str, str], ...] = (
    ("latency_s", "Latency per request (mean)", "s"),
    ("total_tokens", "Tokens per request (mean)", ""),
    ("search_count", "Searches per request (mean)", ""),
    ("research_attempts", "Research attempts (mean, max 3)", ""),
    ("fallback_used", "Requests that fell back to Groq", "rate"),
)


def collect(results: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten an iterable of LangSmith `evaluate()` rows into plain dicts."""
    rows = []
    for item in results:
        run, example = item["run"], item["example"]
        scores: dict[str, float | None] = {}
        comments: dict[str, str] = {}
        for result in (item.get("evaluation_results") or {}).get("results", []):
            key = getattr(result, "key", None)
            if key is None:
                continue
            scores[key] = getattr(result, "score", None)
            comments[key] = getattr(result, "comment", None) or ""
        metadata = getattr(example, "metadata", None) or {}
        rows.append({
            "key": metadata.get("key") or str(getattr(example, "id", "")),
            "category": metadata.get("category", "uncategorised"),
            "query": (getattr(example, "inputs", None) or {}).get("query", ""),
            "reference": getattr(example, "outputs", None) or {},
            "outputs": getattr(run, "outputs", None) or {},
            "scores": scores,
            "comments": comments,
        })
    return rows


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Mean of every metric that applied (score is not None), overall and per category."""
    overall: dict[str, list[float]] = defaultdict(list)
    by_category: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        for key, score in row["scores"].items():
            if score is None:
                continue
            overall[key].append(float(score))
            by_category[row["category"]][key].append(float(score))

    outputs = [row["outputs"] for row in rows]
    references = [row["reference"] for row in rows]
    summary: dict[str, float | None] = {}
    for evaluator in SUMMARY_EVALUATORS:
        result = evaluator(outputs, references)
        for item in result.get("results", [result]):
            if "key" in item:
                summary[item["key"]] = item.get("score")

    return {
        "n": len(rows),
        "metrics": {key: _mean(values) for key, values in overall.items()},
        "counts": {key: len(values) for key, values in overall.items()},
        "summary": summary,
        "by_category": {
            category: {key: _mean(values) for key, values in metrics.items()}
            for category, metrics in sorted(by_category.items())
        },
        "category_sizes": {
            category: sum(1 for row in rows if row["category"] == category)
            for category in sorted({row["category"] for row in rows})
        },
    }


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def render_markdown(agg: dict[str, Any], meta: dict[str, Any]) -> str:
    metrics, summary, counts = agg["metrics"], agg["summary"], agg["counts"]
    lines = [
        "# Evaluation results",
        "",
        f"*Generated {meta.get('generated_at', datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))} · "
        f"dataset `{meta.get('dataset', '?')}` ({agg['n']} examples) · variant `{meta.get('variant', 'baseline')}` · "
        f"main model `{meta.get('main_model', '?')}` · judge `{meta.get('judge', 'off')}`"
        + (f" · engine `{meta['research_engine']}`" if meta.get("research_engine") else "")
        + "*",
        "",
    ]
    if meta.get("judge_self"):
        lines += [
            "> **Warning:** the judge is the same model that wrote the answers, so faithfulness and the other judge scores",
            "> are probably optimistic. Set `EVAL_JUDGE_MODEL` (or `EVAL_JUDGE_PROVIDER=groq`) to a different model.",
            "",
        ]
    lines += [
        "## Quality",
        "",
        "| Metric | Score | Examples |",
        "|---|---:|---:|",
    ]
    for key, label in HEADLINE_METRICS:
        value = summary.get(key) if key in summary else metrics.get(key)
        if value is None and key not in metrics and key not in summary:
            continue
        lines.append(f"| {label} | {_pct(value)} | {counts.get(key, agg['n'])} |")
    if summary.get("router_f1") is not None:
        lines.append(f"| Router F1 (research as positive class) | {summary['router_f1']:.2f} | {counts.get('route_accuracy', 0)} |")

    lines += ["", "## Cost and speed", "", "| Metric | Value |", "|---|---:|"]
    for key, label, unit in COST_METRICS:
        value = metrics.get(key)
        if value is None:
            continue
        lines.append(f"| {label} | {_pct(value) if unit == 'rate' else (f'{value:,.1f}' + (f' {unit}' if unit else ''))} |")
    for key, label in (("latency_p50_s", "Latency p50"), ("latency_p95_s", "Latency p95")):
        if summary.get(key) is not None:
            lines.append(f"| {label} | {summary[key]:.1f} s |")

    cats = agg["by_category"]
    shown = [(key, label) for key, label in HEADLINE_METRICS if any(key in cats[c] for c in cats)][:8]
    if cats and shown:
        lines += ["", "## By category", "", "| Category (n) | " + " | ".join(label for _, label in shown) + " |",
                  "|---|" + "---:|" * len(shown)]
        for category, values in cats.items():
            cells = [_pct(values.get(key)) for key, _ in shown]
            lines.append(f"| {category} ({agg['category_sizes'][category]}) | " + " | ".join(cells) + " |")

    lines += ["", "_n/a = the check did not apply to any example in that group (for instance, citations on a chat answer)._", ""]
    return "\n".join(lines)


def load_thresholds(path: Path | str) -> dict[str, float]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {key: float(value) for key, value in data.items() if not key.startswith("_")}


def check_thresholds(agg: dict[str, Any], thresholds: dict[str, float]) -> list[str]:
    """Return one message per metric below its minimum. A metric with no data fails loudly instead of passing silently."""
    failures = []
    for key, minimum in thresholds.items():
        value = agg["summary"].get(key) if key in agg["summary"] else agg["metrics"].get(key)
        if value is None:
            failures.append(f"{key}: no data (needed >= {minimum:.2f})")
        elif value + 1e-9 < minimum:
            failures.append(f"{key}: {value:.2f} < {minimum:.2f}")
    return failures
