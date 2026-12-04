"""Claim verification for research reports."""

import re
from typing import Any

from app.agents.research.sources import classify_source

BLOCKING_ISSUES = {"unsupported", "misattributed", "invalid_citation"}

MIN_BLOCKING_CLAIMS_TO_REJECT = 1

_CITATION = re.compile(r"\[\s*(Sources?\s*\d+(?:\s*[,;]\s*(?:Sources?\s*)?\d+)*)\s*\]", re.IGNORECASE)
_SOURCES_HEADING = re.compile(r"^[ \t]*(?:#{1,6}[ \t]*)?\**(?:Sources|References|Citations)\**[ \t]*:?[ \t]*$", re.IGNORECASE | re.MULTILINE)
_URL = re.compile(r"https?://\S+")
_DERIVED = re.compile(
    r"\b(derived|calculated|computed|our (?:own )?(?:calculation|estimate|analysis)|"
    r"illustrative|hypothetical|for example|for instance|assuming|assumes|author'?s? (?:analysis|estimate)|"
    r"rule of thumb|back-of-(?:the-)?envelope)\b",
    re.IGNORECASE,
)
_UNITS = (
    r"%|percent|x|×|k|m|b|million|billion|trillion|ms|seconds?|minutes?|hours?|days?|weeks?|months?|"
    r"years?|words?|tokens?|steps?|agents?|systems?|models?|tasks?|benchmarks?|sources?|studies|papers?|"
    r"organi[sz]ations?|companies|users?|calls?|requests?|queries|points?|pp|bps|gb|mb|tb|usd|dollars?"
)
_FIGURE = re.compile(
    rf"(?<![\w.$])(?P<num>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)(?P<unit>\s?(?:{_UNITS})\b|\s?%)?",
    re.IGNORECASE,
)


def _normalise_text(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    text = re.sub(r"\s*(?:percent|per cent)\b", "%", text)
    text = re.sub(r"(\d)\s+%", r"\1%", text)
    return text


def _canonical_number(token: str) -> str:
    token = token.replace(",", "")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token


def _extract_figures(unit_text: str) -> list[dict[str, Any]]:
    """Return specific, checkable figures: percentages, decimals, 4-digit years, comma numbers, counts with units."""
    cleaned = _CITATION.sub(" ", _URL.sub(" ", unit_text))
    figures: list[dict[str, Any]] = []
    seen: set[tuple[str, bool]] = set()
    for match in _FIGURE.finditer(cleaned):
        raw_number = match.group("num")
        unit = (match.group("unit") or "").strip().lower()
        number = _canonical_number(raw_number)
        is_percent = unit in {"%", "percent"}
        is_year = bool(re.fullmatch(r"(19|20)\d{2}", number)) and not unit
        has_shape = "." in raw_number or "," in raw_number
        is_count = bool(unit) and not is_percent and float(number) >= 10
        if not (is_percent or is_year or has_shape or is_count):
            continue
        key = (number, is_percent)
        if key in seen:
            continue
        seen.add(key)
        figures.append({"number": number, "percent": is_percent, "display": f"{raw_number}{'%' if is_percent else (' ' + unit if unit else '')}"})
    return figures


def _contains_figure(normalised_source: str, figure: dict[str, Any]) -> bool:
    number = re.escape(figure["number"])
    if figure["percent"]:
        return bool(re.search(rf"(?<![\d.]){number}(?:\.0+)?%", normalised_source))
    return bool(re.search(rf"(?<![\d.]){number}(?:\.0+)?(?![\d])", normalised_source))


def _citation_numbers(unit_text: str) -> list[int]:
    numbers: list[int] = []
    for match in _CITATION.finditer(unit_text):
        for value in re.findall(r"\d+", match.group(1)):
            number = int(value)
            if number not in numbers:
                numbers.append(number)
    return numbers


def _split_units(report: str) -> list[str]:
    heading = None
    for match in _SOURCES_HEADING.finditer(report):
        heading = match
    body = report[: heading.start()] if heading else report

    units: list[str] = []
    in_code = False
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not stripped or re.match(r"^#{1,6}\s", stripped) or re.match(r"^[-=|:\s]+$", stripped):
            continue
        stripped = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", stripped)
        if stripped.startswith("|"):
            units.append(stripped)
            continue
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[\"“(*])", stripped):
            sentence = sentence.strip()
            if not sentence:
                continue
            if units and _CITATION.fullmatch(sentence.rstrip(".")):
                units[-1] = f"{units[-1]} {sentence}"
            else:
                units.append(sentence)
    return units


def verify_report(report: str, evidence: list[dict[str, str]]) -> dict[str, Any]:
    """Check every cited figure against the numbered evidence the writer was given."""
    texts = [
        _normalise_text(f"{item.get('title', '')}\n{item.get('content', '')}") for item in evidence or []
    ]
    flagged: list[dict[str, Any]] = []
    weak: list[dict[str, Any]] = []
    uncited: list[dict[str, Any]] = []
    checked_claims = checked_figures = supported_figures = 0

    for unit in _split_units(report or ""):
        figures = _extract_figures(unit)
        cited = _citation_numbers(unit)
        derived = bool(_DERIVED.search(unit))
        claim_preview = re.sub(r"\s+", " ", unit)[:320]

        invalid = [number for number in cited if number < 1 or number > len(texts)]
        if invalid:
            flagged.append({"claim": claim_preview, "issue": "invalid_citation", "figures": [], "cited": cited, "found_in": [], "invalid": invalid})
            cited = [number for number in cited if number not in invalid]

        if not cited:
            if figures and not derived and not unit.lstrip().startswith("|"):
                uncited.append({"claim": claim_preview, "issue": "uncited", "figures": [f["display"] for f in figures]})
            continue

        checked_claims += 1
        if not figures or derived:
            continue

        unit_issue: dict[str, Any] | None = None
        weak_only: list[str] = []
        for figure in figures:
            checked_figures += 1
            in_cited = [number for number in cited if _contains_figure(texts[number - 1], figure)]
            if in_cited:
                supported_figures += 1
                if all(classify_source(evidence[number - 1].get("url", ""))[0] == 4 for number in in_cited):
                    weak_only.append(figure["display"])
                continue
            elsewhere = [
                index + 1 for index, text in enumerate(texts) if index + 1 not in cited and _contains_figure(text, figure)
            ]
            issue = "misattributed" if elsewhere else "unsupported"
            if unit_issue is None:
                unit_issue = {"claim": claim_preview, "issue": issue, "figures": [], "cited": cited, "found_in": []}
            elif issue == "unsupported":
                unit_issue["issue"] = "unsupported"
            unit_issue["figures"].append(figure["display"])
            for number in elsewhere:
                if number not in unit_issue["found_in"]:
                    unit_issue["found_in"].append(number)
        if unit_issue:
            flagged.append(unit_issue)
        if weak_only:
            weak.append({"claim": claim_preview, "figures": weak_only, "cited": cited})

    blocking = [item for item in flagged if item["issue"] in BLOCKING_ISSUES]
    parts = [f"Checked {checked_figures} specific figure(s) across {checked_claims} cited claim(s): {supported_figures} matched the cited source text"]
    if blocking:
        parts.append(f"{len(blocking)} claim(s) could not be matched")
    if uncited:
        parts.append(f"{len(uncited)} uncited figure claim(s)")
    if weak:
        parts.append(f"{len(weak)} rely only on weak sources")
    return {
        "checked_claims": checked_claims,
        "checked_figures": checked_figures,
        "supported_figures": supported_figures,
        "flagged": flagged,
        "uncited": uncited,
        "weak": weak,
        "blocking_count": len(blocking),
        "summary": "; ".join(parts) + ".",
    }


def describe_issue(item: dict[str, Any]) -> str:
    figures = ", ".join(item.get("figures") or []) or "a citation"
    cited = ", ".join(f"Source {n}" for n in item.get("cited") or []) or "no source"
    if item["issue"] == "invalid_citation":
        invalid = ", ".join(f"Source {n}" for n in item.get("invalid") or [])
        return f'cites {invalid}, which does not exist: "{item["claim"]}"'
    if item["issue"] == "misattributed":
        found = ", ".join(f"Source {n}" for n in item.get("found_in") or [])
        return f'{figures} is not in {cited} but appears in {found}; fix the citation: "{item["claim"]}"'
    if item["issue"] == "uncited":
        return f'{figures} has no citation: "{item["claim"]}"'
    return f'{figures} does not appear in {cited}; remove it, find a source, or label it "(derived)": "{item["claim"]}"'


def verification_feedback(checks: dict[str, Any], limit: int = 8) -> str:
    items = [item for item in checks.get("flagged", []) if item["issue"] in BLOCKING_ISSUES][:limit]
    if not items:
        return ""
    lines = [f"- {describe_issue(item)}" for item in items]
    return (
        "Automated claim verification found figures that the cited sources do not contain:\n"
        + "\n".join(lines)
        + "\nFix every item: correct the citation, drop the figure, or clearly label it as your own derived calculation."
    )


def verification_note(checks: dict[str, Any], limit: int = 6) -> str:
    items = [item for item in checks.get("flagged", []) if item["issue"] in BLOCKING_ISSUES][:limit]
    if not items:
        return ""
    bullets = "\n".join(f"- {', '.join(item.get('figures') or ['citation'])}: \"{item['claim'][:160]}\"" for item in items)
    return (
        "\n\n> **Verification note:** an automated check could not find the following figures in the source text cited "
        "for them, so treat them as unconfirmed:\n>\n" + "\n".join(f"> {line}" for line in bullets.splitlines())
    )
