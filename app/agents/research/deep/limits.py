"""Operator-controlled limits for deep research (all env-driven, read at call time so they can change without a deploy)."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from app.core import counters


def _int_env(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.getenv(name, "").strip() or default))
    except ValueError:
        return default


def timeout_seconds() -> int:
    return _int_env("DEEP_TIMEOUT_SECONDS", 240, minimum=10)


def max_tokens() -> int:
    return _int_env("DEEP_MAX_TOKENS", 250_000, minimum=1000)


def max_researchers() -> int:
    return _int_env("DEEP_MAX_RESEARCHERS", 4, minimum=1)


def daily_limit() -> int:
    return _int_env("DEEP_DAILY_LIMIT", 20, minimum=0)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def claim_deep_slot(owner_id: str) -> bool:
    """Count one deep run for this user today. False (and nothing counted) once the daily limit is reached."""
    limit = daily_limit()
    if limit == 0:
        return True
    key = f"deep:{_today()}:{owner_id}"
    if counters.incr(key, ttl_seconds=2 * 86400) > limit:
        counters.decr(key)  # a refused run must not use up the allowance
        return False
    return True


def reset_for_tests() -> None:
    counters.reset_for_tests()
