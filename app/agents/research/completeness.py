"""Honest disclosure for research that did not finish (deep mode)."""
from __future__ import annotations

from typing import Any

_MAX_LISTED = 8

_REASON_TEXT = {
    "error": "the deep research agent stopped early because of an error",
    "time": "the time budget for deep research ran out",
    "tokens": "the token budget for deep research ran out",
}


def _clean(questions: Any) -> list[str]:
    out: list[str] = []
    for item in questions or []:
        text = " ".join(str(item or "").split())
        if text and text not in out:
            out.append(text[:300])
    return out


def is_incomplete(engine_used: str | None, unanswered: Any, stop_reason: str | None) -> bool:
    """Only completed deep runs are judged here; anything else (no engine reported) gets no notice."""
    if str(engine_used or "") not in {"deep", "deep_partial"}:
        return False
    return str(engine_used) == "deep_partial" or bool(_clean(unanswered)) or bool(stop_reason)


def build_incomplete_notice(engine_used: str | None, unanswered: Any, stop_reason: str | None) -> str:
    """Markdown block to append to the final report, or "" when the research was complete."""
    if not is_incomplete(engine_used, unanswered, stop_reason):
        return ""
    questions = _clean(unanswered)
    reason = stop_reason or ("error" if str(engine_used) == "deep_partial" else "")
    lines = ["### Research completeness warning"]
    if reason in _REASON_TEXT:
        lines.append(f"This research is **incomplete**: {_REASON_TEXT[reason]}.")
    else:
        lines.append("This research is **incomplete**: the collected evidence does not cover every question.")
    if questions:
        lines.append("**These questions were not researched or are not supported by the collected sources:**")
        lines.extend(f"- {q}" for q in questions[:_MAX_LISTED])
        if len(questions) > _MAX_LISTED:
            lines.append(f"- ...and {len(questions) - _MAX_LISTED} more")
    lines.append("Treat the findings above as partial. Anything not covered by a cited source should not be assumed.")
    # lines[0..1] are paragraphs; the question list (if any) must stay a tight markdown list under its label.
    head = "\n\n".join(lines[:2])
    tail = "\n".join(lines[2:-1])
    return "\n\n".join(part for part in (head, tail, lines[-1]) if part)
