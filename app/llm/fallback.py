from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any, AsyncIterator, Iterator

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from app.llm.usage import record_manual_call

logger = logging.getLogger("research_agent.fallback")

# Keywords that identify a quota / rate-limit / overload / timeout error from any provider.
_QUOTA_SIGNALS = frozenset({
    "429",
    "quota",
    "rate_limit",
    "rate limit",
    "resource_exhausted",
    "resource exhausted",
    "too many requests",
    "502",
    "503",
    "504",
    "service unavailable",
    "unavailable",
    "high demand",
    "overloaded",
    "timeout",
    "timed out",
    "deadline exceeded",
    "deadline_exceeded",
})

# Transient overloads (503 etc.) get one short retry on the primary before switching provider.
_OVERLOAD_SIGNALS = ("503", "unavailable", "high demand", "overloaded", "502", "504", "deadline")

# Longest we are willing to wait for the primary before failing over to the backup.
# A 429 that says "retry in 9s" is worth waiting for; "retry in 3600s" (daily quota) is not.
MAX_RETRY_WAIT_SECONDS = float(os.getenv("LLM_FALLBACK_MAX_WAIT_SECONDS", "25"))
OVERLOAD_RETRY_WAIT_SECONDS = float(os.getenv("LLM_FALLBACK_OVERLOAD_WAIT_SECONDS", "3"))

LAST_CHANCE_MAX_WAIT_SECONDS = float(os.getenv("LLM_LAST_CHANCE_WAIT_SECONDS", "65"))
LAST_CHANCE_DEFAULT_WAIT_SECONDS = float(os.getenv("LLM_LAST_CHANCE_DEFAULT_WAIT_SECONDS", "30"))
_RATE_LIMIT_SIGNALS = ("429", "rate_limit", "rate limit", "resource_exhausted", "resource exhausted", "too many requests", "quota")
_DAILY_SIGNALS = ("perday", "per_day", "per day", "daily")

# Groq's free tier allows ~8000 tokens/minute; a request bigger than that is refused (413) after
# wasting a call. ~4 characters per token. Set to 0 to disable the pre-check.
FALLBACK_MAX_INPUT_CHARS = int(os.getenv("LLM_FALLBACK_MAX_INPUT_CHARS", "24000"))

_RETRY_PATTERNS = (
    re.compile(r"retry in ([\d.]+)\s*s", re.IGNORECASE),
    re.compile(r"retrydelay['\"]?\s*:\s*['\"]?([\d.]+)\s*s", re.IGNORECASE),
)


def _is_quota_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(signal in text for signal in _QUOTA_SIGNALS)


def _retry_wait(exc: BaseException) -> float | None:
    """Seconds to wait before one retry on the primary, or None to fail over straight away."""
    text = str(exc)
    for pattern in _RETRY_PATTERNS:
        match = pattern.search(text)
        if match:
            try:
                wait = float(match.group(1)) + 1.0
            except ValueError:
                continue
            return wait if wait <= MAX_RETRY_WAIT_SECONDS else None
    lowered = text.lower()
    if any(signal in lowered for signal in _OVERLOAD_SIGNALS):
        return OVERLOAD_RETRY_WAIT_SECONDS
    return None


def _last_chance_wait(primary_exc: BaseException) -> float | None:
    """Seconds to wait before one last try of the primary after BOTH providers refused, or None to give up now."""
    if LAST_CHANCE_MAX_WAIT_SECONDS <= 0:
        return None
    text = str(primary_exc)
    lowered = text.lower()
    if not any(signal in lowered for signal in _RATE_LIMIT_SIGNALS):
        return None
    if any(signal in lowered for signal in _DAILY_SIGNALS) or re.search(r"retry in \d+h", lowered):
        return None
    for pattern in _RETRY_PATTERNS:
        match = pattern.search(text)
        if match:
            try:
                wait = float(match.group(1)) + 1.0
            except ValueError:
                continue
            return wait if wait <= LAST_CHANCE_MAX_WAIT_SECONDS else None
    return min(LAST_CHANCE_DEFAULT_WAIT_SECONDS, LAST_CHANCE_MAX_WAIT_SECONDS)


def _check_fallback_fits(messages: list[BaseMessage]) -> None:
    """Raise early (no network call) when the request cannot fit the backup model's limit."""
    if FALLBACK_MAX_INPUT_CHARS <= 0:
        return
    size = 0
    for message in messages:
        content = getattr(message, "content", "")
        size += len(content) if isinstance(content, str) else len(str(content))
    if size > FALLBACK_MAX_INPUT_CHARS:
        raise RuntimeError(
            f"Fallback skipped: request too large for the backup model "
            f"(about {size // 4} tokens, limit about {FALLBACK_MAX_INPUT_CHARS // 4})."
        )


def _short(exc: BaseException, limit: int = 220) -> str:
    text = " ".join(str(exc).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _both_failed(primary_exc: BaseException, fallback_exc: BaseException) -> RuntimeError:
    return RuntimeError(
        f"Primary model failed ({_short(primary_exc)}) and the fallback model also failed "
        f"({_short(fallback_exc)})."
    )


class _ResilientStructured:
    """Structured-output runnable with the same wait-once-then-fail-over behaviour."""

    def __init__(self, primary: Any, fallback: Any | None):
        self._primary = primary
        self._fallback = fallback

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return self._primary.invoke(*args, **kwargs)
        except Exception as exc:
            if not _is_quota_error(exc):
                raise
            wait = _retry_wait(exc)
            if wait is not None:
                logger.warning("Structured call hit a limit; waiting %.0fs and retrying once. Reason: %s", wait, _short(exc))
                time.sleep(wait)
                try:
                    return self._primary.invoke(*args, **kwargs)
                except Exception as retry_exc:
                    if not _is_quota_error(retry_exc):
                        raise
                    exc = retry_exc
            if self._fallback is None:
                raise
            logger.warning("Structured call failing over to fallback. Reason: %s", _short(exc))
            try:
                return self._fallback.invoke(*args, **kwargs)
            except Exception as fb_exc:
                pause = _last_chance_wait(exc)
                if pause is None:
                    raise _both_failed(exc, fb_exc) from fb_exc
                logger.warning("Structured call: both providers rate-limited; waiting %.0fs for a last try.", pause)
                time.sleep(pause)
                try:
                    return self._primary.invoke(*args, **kwargs)
                except Exception as last_exc:
                    raise _both_failed(last_exc, fb_exc) from last_exc

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return await self._primary.ainvoke(*args, **kwargs)
        except Exception as exc:
            if not _is_quota_error(exc):
                raise
            wait = _retry_wait(exc)
            if wait is not None:
                logger.warning("Structured call hit a limit; waiting %.0fs and retrying once (async). Reason: %s", wait, _short(exc))
                await asyncio.sleep(wait)
                try:
                    return await self._primary.ainvoke(*args, **kwargs)
                except Exception as retry_exc:
                    if not _is_quota_error(retry_exc):
                        raise
                    exc = retry_exc
            if self._fallback is None:
                raise
            logger.warning("Structured call failing over to fallback (async). Reason: %s", _short(exc))
            try:
                return await self._fallback.ainvoke(*args, **kwargs)
            except Exception as fb_exc:
                pause = _last_chance_wait(exc)
                if pause is None:
                    raise _both_failed(exc, fb_exc) from fb_exc
                logger.warning("Structured call (async): both providers rate-limited; waiting %.0fs for a last try.", pause)
                await asyncio.sleep(pause)
                try:
                    return await self._primary.ainvoke(*args, **kwargs)
                except Exception as last_exc:
                    raise _both_failed(last_exc, fb_exc) from last_exc

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._primary, name)


class FallbackChatModel(BaseChatModel):
    """
    A LangChain-compatible chat model that, when the primary raises a quota / rate-limit /
    overload / timeout error, waits briefly (when the error says how long) and retries the
    primary once, and only then fails over to a backup provider.
    """

    primary:  BaseChatModel
    fallback: BaseChatModel

    class Config:
        arbitrary_types_allowed = True

    @property
    def _llm_type(self) -> str:
        return "fallback-chat-model"

    # ── with_structured_output ────────────────────────────────────────────────

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        primary_structured = self.primary.with_structured_output(schema, **kwargs)
        try:
            fallback_structured = self.fallback.with_structured_output(schema, **kwargs)
        except Exception as exc:  # backup model may not support this method / schema
            logger.warning("Fallback model cannot do structured output (%s); retry-only mode.", _short(exc))
            fallback_structured = None
        return _ResilientStructured(primary_structured, fallback_structured)

    # ── Internal provider-call instrumentation ────────────────────────────────

    @staticmethod
    def _model_label(model: Any) -> str:
        class_name = type(model).__name__.lower()
        raw_name = getattr(model, "model", None) or getattr(model, "model_name", None) or type(model).__name__
        value = str(raw_name)
        if "groq" in class_name:
            return value if value.lower().startswith("groq/") else f"groq/{value}"
        if "google" in class_name or "gemini" in value.lower():
            return value.split("/", 1)[1] if value.lower().startswith("gemini/") else value
        return value

    def _invoke_sync_provider(self, model: Any, messages: list[BaseMessage], *, fallback: bool,
                              stop: list[str] | None, run_manager: Any, **kwargs: Any) -> ChatResult:
        started = time.perf_counter()
        try:
            result = model._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        except Exception as exc:
            record_manual_call(
                self._model_label(model), duration_ms=int((time.perf_counter() - started) * 1000),
                fallback=fallback, error=exc,
            )
            raise
        record_manual_call(
            self._model_label(model), result, duration_ms=int((time.perf_counter() - started) * 1000),
            fallback=fallback,
        )
        return result

    async def _invoke_async_provider(self, model: Any, messages: list[BaseMessage], *, fallback: bool,
                                     stop: list[str] | None, run_manager: Any, **kwargs: Any) -> ChatResult:
        started = time.perf_counter()
        try:
            result = await model._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        except Exception as exc:
            record_manual_call(
                self._model_label(model), duration_ms=int((time.perf_counter() - started) * 1000),
                fallback=fallback, error=exc,
            )
            raise
        record_manual_call(
            self._model_label(model), result, duration_ms=int((time.perf_counter() - started) * 1000),
            fallback=fallback,
        )
        return result

    # ── Sync ──────────────────────────────────────────────────────────────────

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return self._invoke_sync_provider(self.primary, messages, fallback=False, stop=stop, run_manager=run_manager, **kwargs)
        except Exception as exc:
            if not _is_quota_error(exc):
                raise
            wait = _retry_wait(exc)
            if wait is not None:
                logger.warning("Primary hit a limit; waiting %.0fs and retrying once. Reason: %s", wait, _short(exc))
                time.sleep(wait)
                try:
                    return self._invoke_sync_provider(self.primary, messages, fallback=False, stop=stop, run_manager=run_manager, **kwargs)
                except Exception as retry_exc:
                    if not _is_quota_error(retry_exc):
                        raise
                    exc = retry_exc
            logger.warning("Primary unavailable — failing over to fallback. Reason: %s", _short(exc))
            try:
                _check_fallback_fits(messages)
                return self._invoke_sync_provider(self.fallback, messages, fallback=True, stop=stop, run_manager=run_manager, **kwargs)
            except Exception as fb_exc:
                pause = _last_chance_wait(exc)
                if pause is None:
                    raise _both_failed(exc, fb_exc) from fb_exc
                logger.warning("Primary and fallback are both rate-limited; waiting %.0fs for a last try. Reason: %s", pause, _short(exc))
                time.sleep(pause)
                try:
                    return self._invoke_sync_provider(self.primary, messages, fallback=False, stop=stop, run_manager=run_manager, **kwargs)
                except Exception as last_exc:
                    raise _both_failed(last_exc, fb_exc) from last_exc

    def stream(
        self,
        input: Any,
        config: Any = None,
        **kwargs: Any,
    ) -> Iterator[Any]:
        yielded = False
        primary_exc: BaseException | None = None
        try:
            for chunk in self.primary.stream(input, config=config, **kwargs):
                yielded = True
                yield chunk
            return
        except Exception as exc:
            # Once text has been streamed to the caller, switching providers would duplicate it.
            if yielded or not _is_quota_error(exc):
                raise
            wait = _retry_wait(exc)
            if wait is not None:
                logger.warning("Primary hit a limit during stream; waiting %.0fs and retrying once. Reason: %s", wait, _short(exc))
                time.sleep(wait)
                try:
                    for chunk in self.primary.stream(input, config=config, **kwargs):
                        yielded = True
                        yield chunk
                    return
                except Exception as retry_exc:
                    if yielded or not _is_quota_error(retry_exc):
                        raise
                    exc = retry_exc
            logger.warning("Primary unavailable during stream — failing over to fallback. Reason: %s", _short(exc))
            primary_exc = exc
        fb_yielded = False
        try:
            for chunk in self.fallback.stream(input, config=config, **kwargs):
                fb_yielded = True
                yield chunk
            return
        except Exception as fb_exc:
            pause = None if fb_yielded else _last_chance_wait(primary_exc)
            if pause is None:
                raise _both_failed(primary_exc, fb_exc) from fb_exc
            logger.warning("Primary and fallback are both rate-limited during stream; waiting %.0fs for a last try. Reason: %s", pause, _short(primary_exc))
            first_fb_exc = fb_exc
        time.sleep(pause)
        try:
            yield from self.primary.stream(input, config=config, **kwargs)
        except Exception as last_exc:
            raise _both_failed(last_exc, first_fb_exc) from last_exc

    # ── Async ─────────────────────────────────────────────────────────────────

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return await self._invoke_async_provider(self.primary, messages, fallback=False, stop=stop, run_manager=run_manager, **kwargs)
        except Exception as exc:
            if not _is_quota_error(exc):
                raise
            wait = _retry_wait(exc)
            if wait is not None:
                logger.warning("Primary hit a limit (async); waiting %.0fs and retrying once. Reason: %s", wait, _short(exc))
                await asyncio.sleep(wait)
                try:
                    return await self._invoke_async_provider(self.primary, messages, fallback=False, stop=stop, run_manager=run_manager, **kwargs)
                except Exception as retry_exc:
                    if not _is_quota_error(retry_exc):
                        raise
                    exc = retry_exc
            logger.warning("Primary unavailable (async) — failing over to fallback. Reason: %s", _short(exc))
            try:
                _check_fallback_fits(messages)
                return await self._invoke_async_provider(self.fallback, messages, fallback=True, stop=stop, run_manager=run_manager, **kwargs)
            except Exception as fb_exc:
                pause = _last_chance_wait(exc)
                if pause is None:
                    raise _both_failed(exc, fb_exc) from fb_exc
                logger.warning("Primary and fallback are both rate-limited (async); waiting %.0fs for a last try. Reason: %s", pause, _short(exc))
                await asyncio.sleep(pause)
                try:
                    return await self._invoke_async_provider(self.primary, messages, fallback=False, stop=stop, run_manager=run_manager, **kwargs)
                except Exception as last_exc:
                    raise _both_failed(last_exc, fb_exc) from last_exc

    async def astream(
        self,
        input: Any,
        config: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[Any]:
        yielded = False
        primary_exc: BaseException | None = None
        try:
            async for chunk in self.primary.astream(input, config=config, **kwargs):
                yielded = True
                yield chunk
            return
        except Exception as exc:
            if yielded or not _is_quota_error(exc):
                raise
            wait = _retry_wait(exc)
            if wait is not None:
                logger.warning("Primary hit a limit during astream; waiting %.0fs and retrying once. Reason: %s", wait, _short(exc))
                await asyncio.sleep(wait)
                try:
                    async for chunk in self.primary.astream(input, config=config, **kwargs):
                        yielded = True
                        yield chunk
                    return
                except Exception as retry_exc:
                    if yielded or not _is_quota_error(retry_exc):
                        raise
                    exc = retry_exc
            logger.warning("Primary unavailable during astream — failing over to fallback. Reason: %s", _short(exc))
            primary_exc = exc
        fb_yielded = False
        try:
            async for chunk in self.fallback.astream(input, config=config, **kwargs):
                fb_yielded = True
                yield chunk
            return
        except Exception as fb_exc:
            pause = None if fb_yielded else _last_chance_wait(primary_exc)
            if pause is None:
                raise _both_failed(primary_exc, fb_exc) from fb_exc
            logger.warning("Primary and fallback are both rate-limited during astream; waiting %.0fs for a last try. Reason: %s", pause, _short(primary_exc))
            first_fb_exc = fb_exc
        await asyncio.sleep(pause)
        try:
            async for chunk in self.primary.astream(input, config=config, **kwargs):
                yield chunk
        except Exception as last_exc:
            raise _both_failed(last_exc, first_fb_exc) from last_exc
