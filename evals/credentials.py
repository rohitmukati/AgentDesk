"""Which LangSmith API key the evaluation tools use."""
from __future__ import annotations

import os

EVAL_KEY_VAR = "LANGSMITH_EVAL_API_KEY"
_STANDARD_KEY_VARS = ("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY")


def eval_api_key() -> str | None:
    """The key evaluation should use, or None if no LangSmith key is configured at all."""
    for name in (EVAL_KEY_VAR, *_STANDARD_KEY_VARS):
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return None


def use_eval_key() -> bool:
    """Make this process (the evaluation tool) use the dedicated key. Returns True if a dedicated key was applied."""
    dedicated = (os.getenv(EVAL_KEY_VAR) or "").strip()
    if not dedicated:
        return False
    for name in _STANDARD_KEY_VARS:
        os.environ[name] = dedicated
    return True
