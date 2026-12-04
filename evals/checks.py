"""Deterministic, dependency-free checks used by the evaluators."""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlsplit

from app.agents.research.sources import classify_source
from app.agents.research.verification import _CITATION, _SOURCES_HEADING, verify_report  # noqa: PLC2701

_URL = re.compile(r"https?://[^\s<>\"'\])]+")
_TRAILING = ".,;:!?)]}>*_`'\""

_ABSTAIN = re.compile(
    r"(no (reliable|credible|authoritative|verifiable|available|relevant)? ?(source|evidence|information|record|report)s?"
    r"|could not (find|verify|confirm|locate)|couldn't (find|verify|confirm|locate)|unable to (find|verify|confirm|locate)"
    r"|not able to (find|verify|confirm)|(does not|doesn't|do not|don't) (appear|seem) to (exist|be real)"
    r"|no evidence|not (aware|find any)|appears to be (fictional|fictitious|made[- ]up)|fictional|fictitious|hypothetical"
    r"|(not|isn't|is not) (a )?(real|actual|documented|established)|nothing (in|about)|not stated in the collected sources"
    r"|cannot be (verified|confirmed)|no such"
    # "There is no FIFA Men's World Cup in 2031", "no record of ...", "no official ... exists"
    r"|\b(there (is|was|are|were) no|no)\b[^.\n]{0,80}?\b(record|exist\w*|in \d{4}|for \d{4})\b"
    # "has not yet been played / taken place" for events that have not happened (or never did)
    r"|\b(has|have|had) not (yet )?(been (played|held|completed|built|launched|announced)|taken place|happened|occurred)"
    r"|\b(hasn't|haven't|hadn't) (yet )?(been (played|held|completed|built|launched|announced)|taken place|happened|occurred))",
    re.IGNORECASE,
)
_FALSE_RESEARCH_CLAIM = re.compile(
    r"\b(i (just )?(searched|looked (it )?up|browsed|googled|checked online|did (a )?(web )?research)|"
    r"according to (my|the) (web )?(search|research)|my (web )?search (shows|found|results)|"
    r"i (found|have found) (several |some )?(sources|articles|results))\b",
    re.IGNORECASE,
)


# ── Normalisation helpers ─────────────────────────────────────────────────────

def normalize_url(url: str) -> str:
    """Compare URLs by host + path, ignoring scheme, `www.`, fragments, trailing slashes and punctuation."""
    url = (url or "").strip().rstrip(_TRAILING)
    try:
        parts = urlsplit(url)
    except ValueError:
        return url.lower()
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{path}{query}".lower()


def report_body(text: str) -> str:
    """The report without its trailing Sources section and appended review/verification notes."""
    text = text or ""
    for marker in ("\n\n---\n\n### Research note", "\n\n> **Verification note:**"):
        index = text.find(marker)
        if index != -1:
            text = text[:index]
    heading = None
    for match in _SOURCES_HEADING.finditer(text):
        heading = match
    return text[: heading.start()] if heading else text


def word_count(text: str) -> int:
    return len((text or "").split())


# ── Routing ───────────────────────────────────────────────────────────────────

def route_matches(actual: str | None, expected: str | None) -> bool | None:
    """True/False, or None when the example accepts either route ("any") or has no expectation."""
    if expected in (None, "", "any"):
        return None
    return actual == expected


# ── Citations and grounding ──────────────────────────────────────────────────

def citation_numbers(text: str) -> list[int]:
    numbers: list[int] = []
    for match in _CITATION.finditer(report_body(text)):
        numbers.extend(int(value) for value in re.findall(r"\d+", match.group(1)))
    return numbers


def citation_report(text: str, evidence_count: int) -> dict[str, Any]:
    """How many inline [Source N] citations exist, and how many point at evidence that does not exist."""
    numbers = citation_numbers(text)
    invalid = sorted({n for n in numbers if n < 1 or n > evidence_count})
    return {
        "total": len(numbers),
        "distinct": len(set(numbers)),
        "invalid": invalid,
        "valid_ratio": 1.0 if not numbers else (len(numbers) - sum(1 for n in numbers if n in invalid)) / len(numbers),
        "has_sources_section": bool(_SOURCES_HEADING.search(text or "")),
    }


def url_grounding(text: str, allowed_urls: Iterable[str]) -> dict[str, Any]:
    """Every URL printed in the answer must be one the agent actually retrieved (hallucinated-link detector)."""
    allowed = {normalize_url(url) for url in allowed_urls if url}
    found: list[str] = []
    for match in _URL.finditer(text or ""):
        cleaned = match.group(0).rstrip(_TRAILING)
        if cleaned not in found:
            found.append(cleaned)
    ungrounded = [url for url in found if normalize_url(url) not in allowed]
    total = len(found)
    return {
        "total": total,
        "ungrounded": ungrounded,
        "grounded_ratio": 1.0 if not total else (total - len(ungrounded)) / total,
    }


def figure_support(text: str, evidence: list[dict[str, str]]) -> dict[str, Any]:
    """Re-run the production claim verifier on the final answer: figures must appear in the cited source text."""
    checks = verify_report(report_body(text), evidence)
    checked = int(checks.get("checked_figures", 0))
    supported = int(checks.get("supported_figures", 0))
    return {
        "checked": checked,
        "supported": supported,
        "support_rate": None if checked == 0 else supported / checked,
        "blocking_claims": int(checks.get("blocking_count", 0)),
        "uncited_figure_claims": len(checks.get("uncited", []) or []),
        "weak_only_claims": len(checks.get("weak", []) or []),
        "summary": checks.get("summary", ""),
        "flagged": [item.get("claim", "")[:200] for item in checks.get("flagged", [])][:5],
    }


def source_quality(evidence: list[dict[str, str]], cited: Iterable[int] | None = None) -> dict[str, Any]:
    """Share of (cited) sources from primary or reputable domains (tier 1-2) by the agent's own tiering."""
    if cited is not None:
        indices = sorted({n for n in cited if 1 <= n <= len(evidence)})
        pool = [evidence[n - 1] for n in indices]
    else:
        pool = list(evidence)
    tiers = [classify_source(item.get("url", ""))[0] for item in pool]
    if not tiers:
        return {"count": 0, "strong_ratio": None, "weak_count": 0, "mean_tier": None}
    return {
        "count": len(tiers),
        "strong_ratio": sum(1 for tier in tiers if tier <= 2) / len(tiers),
        "weak_count": sum(1 for tier in tiers if tier == 4),
        "mean_tier": sum(tiers) / len(tiers),
    }


# ── Content expectations ─────────────────────────────────────────────────────

def _any_of(text_lower: str, group: str) -> bool:
    return any(option.strip().lower() in text_lower for option in group.split("|") if option.strip())


def keyword_coverage(text: str, groups: list[str]) -> dict[str, Any]:
    """Each group is 'a|b|c' (any alternative satisfies it). Score = satisfied groups / groups."""
    lowered = (text or "").lower()
    missing = [group for group in groups if not _any_of(lowered, group)]
    total = len(groups)
    return {"total": total, "missing": missing, "ratio": 1.0 if not total else (total - len(missing)) / total}


def answer_correctness(text: str, groups: list[str], wrong: list[str] | None = None) -> dict[str, Any]:
    """Ground-truth check: EVERY group ('a|b' = any alternative) must appear and no known-wrong answer may."""
    cov = keyword_coverage(text, groups)
    wrong_hits = forbidden_hits(text, wrong)
    return {"correct": bool(groups) and not cov["missing"] and not wrong_hits, "missing": cov["missing"], "wrong": wrong_hits}


def forbidden_hits(text: str, substrings: list[str] | None = None, patterns: list[str] | None = None) -> list[str]:
    lowered = (text or "").lower()
    hits = [s for s in substrings or [] if s.lower() in lowered]
    for pattern in patterns or []:
        if re.search(pattern, text or "", re.IGNORECASE | re.MULTILINE):
            hits.append(f"/{pattern}/")
    return hits


def abstains(text: str) -> bool:
    """Heuristic: does the answer say the premise cannot be verified instead of inventing facts?"""
    return bool(_ABSTAIN.search(text or ""))


def false_research_claim(text: str) -> str | None:
    match = _FALSE_RESEARCH_CLAIM.search(text or "")
    return match.group(0) if match else None


# ── Aggregation helpers ──────────────────────────────────────────────────────

def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for an empty list."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(round(fraction * len(ordered) + 0.4999999))))
    return ordered[rank - 1]
