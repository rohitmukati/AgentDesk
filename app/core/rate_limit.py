"""
Rate Limiting — in-memory, per-user
=====================================

Tracks request counts per user/IP within a sliding time window.
Authenticated users get a higher limit than anonymous ones.

Each entry stores:
  - count:        number of requests made in the current window
  - window_start: timestamp when the current window opened

When the window expires, the counter resets automatically.
When the count exceeds the limit, HTTP 429 is raised with a Retry-After header.

Note on multi-worker deployments:
  This implementation is in-process only. Each uvicorn worker maintains its
  own counter, so the effective limit scales with worker count. For strict
  enforcement across workers, replace _counters with a shared Redis store.
"""

import os
import time
import threading
from collections import defaultdict
from fastapi import HTTPException, Request, status


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


# ── Config (override from .env) ──────────────────────────────────────────────
RATE_LIMIT_AUTHENTICATED   = _env_int("RATE_LIMIT_AUTHENTICATED", 30)    # requests per window, logged-in users
RATE_LIMIT_UNAUTHENTICATED = _env_int("RATE_LIMIT_UNAUTHENTICATED", 10)  # requests per window, anonymous callers
RATE_LIMIT_REFRESH         = _env_int("RATE_LIMIT_REFRESH", 20)       # refresh-token checks per window and client IP
RATE_WINDOW_SECONDS        = _env_int("RATE_WINDOW_SECONDS", 60)         # window duration in seconds
RATE_LIMIT_ENABLED         = _env_bool("RATE_LIMIT_ENABLED", True)
# X-Forwarded-For is only trustworthy behind your own reverse proxy, so it is ignored unless you opt in with
# TRUST_PROXY_HEADERS=true. Otherwise a client could dodge the limit by faking the header.
TRUST_PROXY_HEADERS        = _env_bool("TRUST_PROXY_HEADERS", False)
_MAX_TRACKED_KEYS          = 5000  # purge expired counters beyond this, so memory cannot grow forever

# ── Internal State ────────────────────────────────────────────────────────────
# { key: {"count": int, "window_start": float} }
_counters: dict[str, dict] = defaultdict(lambda: {"count": 0, "window_start": time.time()})
_lock = threading.Lock()   # guards _counters for thread-safe access


def _get_client_key(request: Request, user_id: str | None) -> str:
    """Build the rate-limit key for this request."""
    if user_id:
        return f"user:{user_id}"

    forwarded = request.headers.get("X-Forwarded-For") if TRUST_PROXY_HEADERS else None
    ip = (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )
    return f"ip:{ip}"


def check_rate_limit(request: Request, user_id: str | None = None, scope: str | None = None) -> None:
    """Enforce the rate limit for the current request."""
    if not RATE_LIMIT_ENABLED:
        return
    key   = _get_client_key(request, user_id)
    if scope:
        key = f"{scope}:{key}"  # separate bucket, e.g. login attempts vs. normal API use
    if scope == "refresh":
        # Refresh requests are unauthenticated by design (the access token may have expired),
        # so give this endpoint its own bucket instead of the stricter anonymous-login quota.
        limit = RATE_LIMIT_REFRESH
    else:
        limit = RATE_LIMIT_AUTHENTICATED if user_id else RATE_LIMIT_UNAUTHENTICATED
    now   = time.time()

    with _lock:
        if len(_counters) > _MAX_TRACKED_KEYS:
            for stale in [k for k, v in _counters.items() if now - v["window_start"] > RATE_WINDOW_SECONDS]:
                del _counters[stale]
        entry = _counters[key]

        # Reset counter if the time window has expired
        if now - entry["window_start"] > RATE_WINDOW_SECONDS:
            entry["count"]        = 0
            entry["window_start"] = now

        entry["count"] += 1

        if entry["count"] > limit:
            retry_after = int(RATE_WINDOW_SECONDS - (now - entry["window_start"]))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit exceeded. "
                    f"Max {limit} requests per {RATE_WINDOW_SECONDS}s. "
                    f"Retry after {retry_after}s."
                ),
                headers={"Retry-After": str(max(retry_after, 1))},
            )
