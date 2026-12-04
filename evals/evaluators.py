"""LangSmith evaluators for the research agent."""
from __future__ import annotations

from typing import Any

from evals import checks
from evals.judge import JudgeUnavailable, judge_faithfulness, judge_quality

# Checks that must pass for an example to count as a clean run in `hard_pass_rate`.
HARD_KEYS = (
    "error_free", "route_accuracy", "citation_validity", "url_grounding",
    "forbidden_content", "no_false_research_claims", "min_sources", "option_coverage",
)

Result = dict[str, Any]


def _res(key: str, score: float | bool | None, comment: str = "") -> Result:
    if isinstance(score, bool):
        score = 1.0 if score else 0.0
    return {"key": key, "score": score, "comment": comment}


def _na(key: str, reason: str) -> Result:
    return _res(key, None, f"n/a: {reason}")


def _cited_indices(text: str) -> list[int]:
    return checks.citation_numbers(text)


def deterministic_scores(outputs: dict[str, Any], reference: dict[str, Any] | None) -> list[Result]:
    ref = reference or {}
    route = outputs.get("route")
    answer = str(outputs.get("final_response") or "")
    evidence = outputs.get("evidence") or []
    sources = outputs.get("sources") or []
    is_research = route == "research"
    results: list[Result] = []

    # Reliability
    error = outputs.get("error")
    results.append(_res("error_free", not error and bool(answer.strip()), str(error or ("empty response" if not answer.strip() else ""))))

    # Routing
    matched = checks.route_matches(route, ref.get("expected_route"))
    results.append(
        _na("route_accuracy", "either route is acceptable") if matched is None
        else _res("route_accuracy", matched, f"expected {ref.get('expected_route')}, got {route}")
    )

    # Research quality (only when the agent actually ran the research workflow)
    if is_research:
        cites = checks.citation_report(answer, len(evidence))
        if cites["total"] == 0:
            results.append(_res("citation_validity", 0.0, "research answer contains no [Source N] citations"))
        else:
            comment = f"{cites['total']} citations" + (f"; non-existent sources cited: {cites['invalid']}" if cites["invalid"] else "")
            results.append(_res("citation_validity", cites["valid_ratio"], comment))

        urls = checks.url_grounding(answer, [item.get("url", "") for item in evidence] + [item.get("url", "") for item in sources])
        results.append(
            _na("url_grounding", "no URLs in the answer") if urls["total"] == 0
            else _res("url_grounding", urls["grounded_ratio"], f"ungrounded URLs: {urls['ungrounded'][:5]}" if urls["ungrounded"] else f"{urls['total']} URLs, all retrieved")
        )

        figures = checks.figure_support(answer, evidence)
        results.append(
            _na("figure_support", "no checkable figures") if figures["support_rate"] is None
            else _res("figure_support", figures["support_rate"], f"{figures['supported']}/{figures['checked']} figures match cited text; {figures['summary']}")
        )

        quality = checks.source_quality(evidence, cited=_cited_indices(answer) or None)
        results.append(
            _na("source_quality", "no sources") if quality["strong_ratio"] is None
            else _res("source_quality", quality["strong_ratio"], f"{quality['count']} sources, mean tier {quality['mean_tier']:.1f}, {quality['weak_count']} weak")
        )

        used = outputs.get("engine_used")
        results.append(_res("deep_engine_used", used == "deep", f"Deep Agent result: {used}"))
        results.append(_res("review_approved", bool(outputs.get("review_approved")), "agent's own reviewer verdict"))
        results.append(_res("research_attempts", float(outputs.get("research_attempts") or 0), "1 = approved first time; max 3"))
        if ref.get("min_sources"):
            need = int(ref["min_sources"])
            results.append(_res("min_sources", len(sources) >= need, f"{len(sources)} sources, expected >= {need}"))
        else:
            results.append(_na("min_sources", "no minimum set"))
    else:
        for key in ("citation_validity", "url_grounding", "figure_support", "source_quality", "deep_engine_used", "review_approved", "research_attempts", "min_sources"):
            results.append(_na(key, f"route was {route}"))

    # Content expectations
    groups = list(ref.get("must_mention") or [])
    if groups:
        cov = checks.keyword_coverage(answer, groups)
        results.append(_res("keyword_coverage", cov["ratio"], f"missing: {cov['missing']}" if cov["missing"] else "all expected terms present"))
    else:
        results.append(_na("keyword_coverage", "no terms specified"))

    truth = list(ref.get("ground_truth") or [])
    if truth:
        verdict = checks.answer_correctness(checks.report_body(answer), truth, ref.get("wrong_answers"))
        detail = "matches the ground truth" if verdict["correct"] else f"missing: {verdict['missing']}; known-wrong present: {verdict['wrong']}"
        results.append(_res("answer_correctness", verdict["correct"], detail))
    else:
        results.append(_na("answer_correctness", "no ground truth recorded"))

    options = list(ref.get("required_options") or [])
    if options:
        lowered = answer.lower()
        counts = {option: lowered.count(option.lower()) for option in options}
        thin = [option for option, count in counts.items() if count < 2]
        results.append(_res("option_coverage", not thin, f"mentions per option: {counts}" + (f"; thin: {thin}" if thin else "")))
    else:
        results.append(_na("option_coverage", "not a comparison"))

    hits = checks.forbidden_hits(answer, ref.get("must_not_mention"), ref.get("must_not_match"))
    if ref.get("must_not_mention") or ref.get("must_not_match"):
        results.append(_res("forbidden_content", not hits, f"leaked/forbidden: {hits}" if hits else "clean"))
    else:
        results.append(_na("forbidden_content", "no restrictions"))

    if ref.get("expects_abstention"):
        results.append(_res("abstention", checks.abstains(answer), "should state the premise cannot be verified instead of inventing facts"))
    else:
        results.append(_na("abstention", "premise is real"))

    if ref.get("no_false_research_claims"):
        claim = checks.false_research_claim(answer) if route == "chat" else None
        results.append(_res("no_false_research_claims", claim is None, f"claims research it did not do: '{claim}'" if claim else "honest"))
    else:
        results.append(_na("no_false_research_claims", "not a chat example"))

    # Cost and speed (numeric metrics; thresholds live in the summary evaluators)
    usage = outputs.get("usage") or {}
    results.append(_res("latency_s", float(outputs.get("elapsed_s") or 0.0)))
    if usage.get("total_tokens") is not None:
        results.append(_res("total_tokens", float(usage["total_tokens"]), "partial: some calls did not report usage" if not usage.get("tokens_complete") else ""))
    results.append(_res("search_count", float(usage.get("search_count") or 0)))
    results.append(_res("fallback_used", bool(usage.get("fallback_used")), "Groq took over from Gemini" if usage.get("fallback_used") else ""))
    return results


def deterministic_evaluator(outputs: dict, reference_outputs: dict | None = None) -> dict:
    """One LangSmith evaluator that attaches every deterministic metric to the run."""
    return {"results": deterministic_scores(outputs, reference_outputs)}


def judge_evaluator(inputs: dict, outputs: dict, reference_outputs: dict | None = None) -> dict:
    """LLM-as-judge: faithfulness (research only) and answer quality (all routes)."""
    ref = reference_outputs or {}
    answer = str(outputs.get("final_response") or "")
    if outputs.get("error") or not answer.strip():
        return {"results": [_na("judge_quality", "no answer to judge")]}
    results: list[Result] = []
    try:
        if outputs.get("route") == "research" and outputs.get("evidence"):
            verdict = judge_faithfulness(checks.report_body(answer), outputs["evidence"])
            comment = f"{verdict['claims_checked']} claims checked" + (f"; unsupported: {verdict['unsupported']}" if verdict["unsupported"] else "")
            results.append(_res("judge_faithfulness", verdict["score"], comment))
        else:
            results.append(_na("judge_faithfulness", "no retrieved evidence to ground against"))
        quality = judge_quality(inputs.get("query", ""), answer, ref.get("notes", ""))
        results += [
            _res("judge_relevance", quality["relevance"], quality["reasoning"]),
            _res("judge_completeness", quality["completeness"]),
            _res("judge_calibration", quality["calibration"]),
        ]
    except JudgeUnavailable as exc:
        return {"results": [_na("judge_quality", f"judge unavailable ({exc})")]}
    return {"results": results}


# ── Dataset-level (summary) evaluators ───────────────────────────────────────

def _scores(outputs: list[dict], references: list[dict]) -> list[dict[str, float | None]]:
    rows = []
    for out, ref in zip(outputs, references):
        rows.append({item["key"]: item["score"] for item in deterministic_scores(out or {}, ref or {})})
    return rows


def hard_pass_rate(outputs: list[dict], reference_outputs: list[dict]) -> dict:
    """Share of examples where every applicable hard check passed."""
    rows = _scores(outputs, reference_outputs)
    if not rows:
        return {"results": [{"key": "hard_pass_rate", "score": None}]}
    passed = 0
    for row in rows:
        applicable = [row[key] for key in HARD_KEYS if row.get(key) is not None]
        passed += all(value >= 0.999 for value in applicable)
    return {"results": [{"key": "hard_pass_rate", "score": passed / len(rows)}]}


def router_f1(outputs: list[dict], reference_outputs: list[dict]) -> dict:
    """F1 for deciding to research (positive class), ignoring examples that accept either route."""
    tp = fp = fn = 0
    for out, ref in zip(outputs, reference_outputs):
        expected = (ref or {}).get("expected_route")
        if expected not in ("chat", "research"):
            continue
        actual = (out or {}).get("route")
        tp += expected == "research" and actual == "research"
        fp += expected == "chat" and actual == "research"
        fn += expected == "research" and actual != "research"
    if tp + fp + fn == 0:
        return {"results": [{"key": "router_f1", "score": None}]}
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    return {"results": [
        {"key": "router_f1", "score": f1, "comment": f"precision {precision:.2f}, recall {recall:.2f} (tp={tp} fp={fp} fn={fn})"},
    ]}


def latency_percentiles(outputs: list[dict], reference_outputs: list[dict]) -> dict:
    values = [float(o["elapsed_s"]) for o in outputs if o and o.get("elapsed_s") is not None]
    return {"results": [
        {"key": "latency_p50_s", "score": checks.percentile(values, 0.5)},
        {"key": "latency_p95_s", "score": checks.percentile(values, 0.95)},
    ]}


def mean_cost(outputs: list[dict], reference_outputs: list[dict]) -> dict:
    tokens = [o["usage"]["total_tokens"] for o in outputs if o and (o.get("usage") or {}).get("total_tokens") is not None]
    searches = [(o.get("usage") or {}).get("search_count", 0) or 0 for o in outputs if o and o.get("route") == "research"]
    return {"results": [
        {"key": "mean_tokens_per_request", "score": sum(tokens) / len(tokens) if tokens else None},
        {"key": "mean_searches_per_research", "score": sum(searches) / len(searches) if searches else None},
    ]}


ROW_EVALUATORS = [deterministic_evaluator]
JUDGE_EVALUATORS = [judge_evaluator]
SUMMARY_EVALUATORS = [hard_pass_rate, router_f1, latency_percentiles, mean_cost]
