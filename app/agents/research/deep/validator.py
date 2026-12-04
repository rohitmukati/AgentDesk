"""Plan validator: deterministic checks on the lead agent's research plan, run in code before any worker is launched."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

MAX_QUESTIONS = 6
MAX_OUTLINE_ITEMS = 8
MIN_QUESTION_CHARS = 8
MAX_QUESTION_CHARS = 300
SIMILARITY_LIMIT = 0.85   # share of words two questions may have in common before one is treated as a duplicate

_WORD = re.compile(r"[a-z0-9]+")


@dataclass
class PlanCheck:
    questions: list[str] = field(default_factory=list)
    outline: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # what was changed, in words the agent can read

    @property
    def ok(self) -> bool:
        return bool(self.questions)


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.lower()))


def _similar(a: frozenset[str], b: frozenset[str]) -> bool:
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= SIMILARITY_LIMIT


def validate_plan(questions: Any, outline: Any = None) -> PlanCheck:
    """Return the cleaned plan plus notes. `ok` is False when no usable research question remains."""
    check = PlanCheck()
    raw_questions = questions if isinstance(questions, (list, tuple)) else []
    if not raw_questions:
        check.notes.append("no research questions were given")

    kept_words: list[frozenset[str]] = []
    for raw in raw_questions:
        text = _clean(raw)
        if len(text) < MIN_QUESTION_CHARS:
            if text:
                check.notes.append(f"dropped a question that is too short to search ({text!r})")
            continue
        if len(text) > MAX_QUESTION_CHARS:
            text = text[:MAX_QUESTION_CHARS].rsplit(" ", 1)[0]
            check.notes.append(f"shortened a question to {MAX_QUESTION_CHARS} characters")
        words = _words(text)
        if any(_similar(words, seen) for seen in kept_words):
            check.notes.append(f"dropped a duplicate question ({text[:60]!r})")
            continue
        kept_words.append(words)
        check.questions.append(text)

    if len(check.questions) > MAX_QUESTIONS:
        check.notes.append(f"kept the first {MAX_QUESTIONS} of {len(check.questions)} questions")
        check.questions = check.questions[:MAX_QUESTIONS]

    seen_outline: set[str] = set()
    for raw in outline if isinstance(outline, (list, tuple)) else []:
        text = _clean(raw)[:120]
        if text and text.lower() not in seen_outline:
            seen_outline.add(text.lower())
            check.outline.append(text)
    check.outline = check.outline[:MAX_OUTLINE_ITEMS]
    return check
