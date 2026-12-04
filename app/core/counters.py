"""Shared fixed-window counters for usage limits (deep-research daily limit, MCP hourly call budget)."""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Protocol

logger = logging.getLogger("research_agent.counters")


class CounterBackend(Protocol):
    def incr(self, key: str, ttl_seconds: int) -> int: ...
    def decr(self, key: str) -> None: ...
    def clear(self) -> None: ...


class MemoryCounters:
    _MAX_KEYS = 10_000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, tuple[int, float]] = {}  # key -> (count, expires_at)

    def incr(self, key: str, ttl_seconds: int) -> int:
        now = time.monotonic()
        with self._lock:
            if len(self._data) > self._MAX_KEYS:
                for stale in [k for k, (_, exp) in self._data.items() if exp <= now]:
                    del self._data[stale]
            count, expires = self._data.get(key, (0, 0.0))
            if expires <= now:
                count, expires = 0, now + ttl_seconds
            count += 1
            self._data[key] = (count, expires)
            return count

    def decr(self, key: str) -> None:
        with self._lock:
            if key in self._data:
                count, expires = self._data[key]
                self._data[key] = (max(0, count - 1), expires)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class RedisCounters:
    def __init__(self, url: str, prefix: str = "research-agent:") -> None:
        import redis  # imported lazily: only needed when REDIS_URL is set

        self._client = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2, decode_responses=True)
        self._prefix = prefix

    def incr(self, key: str, ttl_seconds: int) -> int:
        full = self._prefix + key
        pipe = self._client.pipeline()
        pipe.incr(full)
        pipe.expire(full, ttl_seconds)
        return int(pipe.execute()[0])

    def decr(self, key: str) -> None:
        self._client.decr(self._prefix + key)

    def clear(self) -> None:  # tests / maintenance only
        for key in self._client.scan_iter(self._prefix + "*"):
            self._client.delete(key)


_memory = MemoryCounters()
_redis: CounterBackend | None = None
_redis_url: str | None = None
_init_lock = threading.Lock()


def _redis_backend() -> CounterBackend | None:
    global _redis, _redis_url
    url = (os.getenv("REDIS_URL") or "").strip()
    if not url:
        return None
    with _init_lock:
        if _redis is None or _redis_url != url:
            try:
                _redis, _redis_url = RedisCounters(url), url
            except Exception:
                logger.exception("REDIS_URL is set but the Redis client could not be created; counting in memory")
                return None
        return _redis


def incr(key: str, ttl_seconds: int) -> int:
    """Add one to the counter and return the new value. The counter expires `ttl_seconds` after its last increment."""
    backend = _redis_backend()
    if backend is not None:
        try:
            return backend.incr(key, ttl_seconds)
        except Exception:
            logger.warning("Redis counter unavailable; counting in memory for this call", exc_info=True)
    return _memory.incr(key, ttl_seconds)


def decr(key: str) -> None:
    backend = _redis_backend()
    if backend is not None:
        try:
            backend.decr(key)
            return
        except Exception:
            logger.warning("Redis counter unavailable; adjusting the in-memory count", exc_info=True)
    _memory.decr(key)


def reset_for_tests() -> None:
    _memory.clear()
    if _redis is not None:
        try:
            _redis.clear()
        except Exception:
            pass
