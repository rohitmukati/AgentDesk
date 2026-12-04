"""Compare two saved evaluation runs and flag regressions."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from evals.report import COST_METRICS, HEADLINE_METRICS

LOWER_IS_BETTER = {"latency_s", "total_tokens", "search_count", "research_attempts", "fallback_used",
                   "latency_p50_s", "latency_p95_s", "mean_tokens_per_request", "mean_searches_per_research"}


def _value(run: dict[str, Any], key: str) -> float | None:
    agg = run["aggregate"]
    if key in agg["summary"] and agg["summary"][key] is not None:
        return float(agg["summary"][key])
    value = agg["metrics"].get(key)
    return None if value is None else float(value)


def compare(a: dict[str, Any], b: dict[str, Any], tolerance: float = 0.03) -> tuple[list[dict[str, Any]], list[str]]:
    """Rows for every metric present in either run, and the quality metrics that regressed in ``b``."""
    rows, regressions = [], []
    quality = [(key, label) for key, label in HEADLINE_METRICS]
    cost = [(key, label) for key, label, _ in COST_METRICS] + [("latency_p50_s", "Latency p50 (s)"), ("latency_p95_s", "Latency p95 (s)")]
    for group, metrics in (("quality", quality), ("cost", cost)):
        for key, label in metrics:
            before, after = _value(a, key), _value(b, key)
            if before is None and after is None:
                continue
            delta = None if before is None or after is None else after - before
            regressed = group == "quality" and delta is not None and delta < -tolerance
            if regressed:
                regressions.append(f"{label}: {before:.2f} → {after:.2f}")
            rows.append({"group": group, "key": key, "label": label, "before": before, "after": after, "delta": delta, "regressed": regressed})
    return rows, regressions


def _fmt(value: float | None, group: str, key: str) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.0f}%" if group == "quality" else f"{value:,.1f}"


def render(a: dict[str, Any], b: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    name = lambda run: f"`{run['meta'].get('variant', '?')}` ({run['meta'].get('main_model', '?')})"
    lines = [f"# {name(a)} vs {name(b)}", ""]
    for group, title in (("quality", "Quality (higher is better)"), ("cost", "Cost and speed (lower is better)")):
        subset = [r for r in rows if r["group"] == group]
        if not subset:
            continue
        lines += [f"## {title}", "", "| Metric | Before | After | Change |", "|---|---:|---:|---:|"]
        for r in subset:
            if r["delta"] is None:
                change = ""
            elif group == "quality":
                change = f"{r['delta'] * 100:+.0f} pts" + (" ⚠ regression" if r["regressed"] else "")
            else:
                change = f"{r['delta']:+,.1f}"
            lines.append(f"| {r['label']} | {_fmt(r['before'], group, r['key'])} | {_fmt(r['after'], group, r['key'])} | {change} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("before"), p.add_argument("after")
    p.add_argument("--tolerance", type=float, default=0.03, help="largest acceptable quality drop (0-1 scale)")
    args = p.parse_args(argv)
    a, b = (json.loads(Path(path).read_text(encoding="utf-8")) for path in (args.before, args.after))
    rows, regressions = compare(a, b, args.tolerance)
    print(render(a, b, rows))
    if regressions:
        print("REGRESSIONS:\n  " + "\n  ".join(regressions), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
