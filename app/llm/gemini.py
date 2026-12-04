import logging
import os
import random
import time
from functools import lru_cache
from typing import Any

from langchain_google_genai import ChatGoogleGenerativeAI

from app.core.config import (
    GEMINI_LIGHT_MODEL,
    GEMINI_MODEL,
    GROQ_LIGHT_MODEL,
    GROQ_MODEL,
)
from app.core.request_keys import MissingApiKeyError, current_keys
from app.llm.fallback import (
    _OVERLOAD_SIGNALS,
    _RETRY_PATTERNS,
    FallbackChatModel,
    _is_quota_error,
    _short,
)
from app.llm.usage import UsageTracker

logger = logging.getLogger("research_agent.llm")


def _install_gemini_reasoning_usage_preserver() -> None:
    """Preserve Gemini's explicitly reported zero thoughts-token count."""
    try:
        import langchain_google_genai.chat_models as google_chat_models
    except ImportError:
        logger.warning("Gemini raw usage preservation unavailable: chat_models module not found")
        return

    original = getattr(google_chat_models, "_response_to_result", None)
    if not callable(original) or getattr(original, "_preserves_explicit_reasoning_zero", False):
        return

    def response_to_result_with_raw_thought_usage(response: Any, *args: Any, **kwargs: Any) -> Any:
        stream = bool(kwargs.get("stream", args[0] if args else False))
        raw_usage = getattr(response, "usage_metadata", None)
        raw_thoughts = getattr(raw_usage, "thoughts_token_count", None)
        if raw_thoughts is None and isinstance(raw_usage, dict):
            if "thoughts_token_count" in raw_usage:
                raw_thoughts = raw_usage["thoughts_token_count"]
            elif "thoughtsTokenCount" in raw_usage:
                raw_thoughts = raw_usage["thoughtsTokenCount"]

        result = original(response, *args, **kwargs)

        # These agent calls use invoke(), not streaming. Do not alter per-chunk
        # accounting, where Gemini reports cumulative usage and the adapter diffs it.
        if not stream:
            model_version = getattr(response, "model_version", None) or "unknown"
            def _raw(*names: str) -> Any:
                for name in names:
                    value = (
                        raw_usage.get(name) if isinstance(raw_usage, dict)
                        else getattr(raw_usage, name, None)
                    )
                    if value is not None:
                        return value
                return None

            raw_prompt = _raw("prompt_token_count", "promptTokenCount")
            raw_tool_use = _raw("tool_use_prompt_token_count", "toolUsePromptTokenCount")
            raw_candidates = _raw("candidates_token_count", "candidatesTokenCount")
            raw_cached = _raw("cached_content_token_count", "cachedContentTokenCount")
            raw_total = _raw("total_token_count", "totalTokenCount")
            # Full provider-side picture so every report row can be checked against Google's own
            # numbers: total should equal prompt + tool_use + candidates + thoughts.
            logger.info(
                "[Gemini raw usage] model=%s prompt=%s tool_use=%s candidates=%s thoughts=%s cached=%s total=%s",
                model_version,
                raw_prompt if raw_prompt is not None else "absent",
                raw_tool_use if raw_tool_use is not None else "absent",
                raw_candidates if raw_candidates is not None else "absent",
                raw_thoughts if raw_thoughts is not None else "absent",
                raw_cached if raw_cached is not None else "absent",
                raw_total if raw_total is not None else "absent",
            )
            if raw_thoughts is not None:
                try:
                    count = int(raw_thoughts)
                except (TypeError, ValueError):
                    count = -1
                if count >= 0:
                    for generation in getattr(result, "generations", None) or []:
                        message = getattr(generation, "message", None)
                        usage = getattr(message, "usage_metadata", None)
                        if not isinstance(usage, dict):
                            continue
                        details = dict(usage.get("output_token_details") or {})
                        details["reasoning"] = count
                        usage["output_token_details"] = details
        return result

    response_to_result_with_raw_thought_usage._preserves_explicit_reasoning_zero = True  # type: ignore[attr-defined]
    google_chat_models._response_to_result = response_to_result_with_raw_thought_usage


_install_gemini_reasoning_usage_preserver()


# ── Tunables (all overridable from .env) ──────────────────────────────────────

def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _env_effort(name: str, default: str) -> str | None:
    """'low' | 'medium' | 'high'. 'none' / 'off' / '' disables the parameter entirely."""
    value = os.getenv(name, default).strip().lower()
    return None if value in {"", "none", "off", "false", "0"} else value


# planner / writer / reviewer: real reasoning depth. routing + gap-check: simple structured decisions.
GEMINI_MAIN_REASONING_EFFORT = _env_effort("GEMINI_MAIN_REASONING_EFFORT", "medium")
GEMINI_LIGHT_REASONING_EFFORT = _env_effort("GEMINI_LIGHT_REASONING_EFFORT", "low")
GEMINI_CHAT_REASONING_EFFORT = _env_effort("GEMINI_CHAT_REASONING_EFFORT", "low")
GEMINI_THINK_REASONING_EFFORT = _env_effort("GEMINI_THINK_REASONING_EFFORT", "high")
GEMINI_GAP_REASONING_EFFORT = _env_effort("GEMINI_GAP_REASONING_EFFORT", "medium")
# The reviewer defaults to the main model/effort (unchanged behaviour). Set GEMINI_REVIEWER_MODEL to a
# different or stronger model to get an independent review of the writer's output.
GEMINI_REVIEWER_MODEL = os.getenv("GEMINI_REVIEWER_MODEL") or GEMINI_MODEL
GEMINI_REVIEWER_REASONING_EFFORT = _env_effort(
    "GEMINI_REVIEWER_REASONING_EFFORT", os.getenv("GEMINI_MAIN_REASONING_EFFORT", "medium")
)

# Without a timeout a busy Gemini model can hang silently; with one the error surfaces
# (and the Groq fallback can take over) instead of the UI waiting 90 seconds.
GEMINI_TIMEOUT_SECONDS = _env_float("GEMINI_TIMEOUT_SECONDS", 60)
GROQ_TIMEOUT_SECONDS = _env_float("GROQ_TIMEOUT_SECONDS", 60)

# Library default is 6; every extra internal retry delays the fallback by its own backoff.
GEMINI_MAX_RETRIES = 2

logger.info(
    "Gemini models: main=%s (effort=%s) light=%s (effort=%s) gap=%s (effort=%s) reviewer=%s (effort=%s) think=%s timeout=%ss",
    GEMINI_MODEL, GEMINI_MAIN_REASONING_EFFORT,
    GEMINI_LIGHT_MODEL, GEMINI_LIGHT_REASONING_EFFORT,
    GEMINI_LIGHT_MODEL, GEMINI_GAP_REASONING_EFFORT,
    GEMINI_REVIEWER_MODEL, GEMINI_REVIEWER_REASONING_EFFORT,
    GEMINI_THINK_REASONING_EFFORT, GEMINI_TIMEOUT_SECONDS,
)


DEEP_RATE_LIMIT_MAX_WAIT_SECONDS = float(os.getenv("DEEP_RATE_LIMIT_MAX_WAIT_SECONDS", "75"))
DEEP_RATE_LIMIT_RETRIES = int(os.getenv("DEEP_RATE_LIMIT_RETRIES", "2"))
# Transient provider overload (503 "high demand", 502, 504 deadline exceeded): retry with exponential backoff.
DEEP_OVERLOAD_RETRIES = int(os.getenv("DEEP_OVERLOAD_RETRIES", "4"))
DEEP_OVERLOAD_BASE_WAIT_SECONDS = float(os.getenv("DEEP_OVERLOAD_BASE_WAIT_SECONDS", "4"))
DEEP_OVERLOAD_MAX_WAIT_SECONDS = float(os.getenv("DEEP_OVERLOAD_MAX_WAIT_SECONDS", "30"))


def _is_overload_error(exc: BaseException) -> bool:
    """True for a transient server-side overload (503 / 502 / 504), not a quota or request error."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = f"{type(current).__name__}: {current}".lower()
        if any(signal in text for signal in _OVERLOAD_SIGNALS):
            return True
        current = current.__cause__ or current.__context__
    return False


def _overload_wait(attempt: int) -> float:
    """Exponential backoff with jitter: ~4s, 8s, 16s, 30s (capped)."""
    base = min(DEEP_OVERLOAD_MAX_WAIT_SECONDS, DEEP_OVERLOAD_BASE_WAIT_SECONDS * (2 ** attempt))
    return base + random.uniform(0, base * 0.25)


def _quota_wait(exc: BaseException, cap: float) -> float | None:
    """Seconds Google asks us to wait ("retry in 49.2s"), when that is short enough to be worth waiting for."""
    text = str(exc)
    for pattern in _RETRY_PATTERNS:
        match = pattern.search(text)
        if match:
            try:
                wait = float(match.group(1)) + 1.0
            except ValueError:
                continue
            return wait if wait <= cap else None
    return None


class _PatientGemini(ChatGoogleGenerativeAI):
    """Gemini that waits out a per-minute quota error or a transient 503/504 overload instead of failing."""

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> Any:
        quota_attempt = 0
        overload_attempt = 0
        while True:
            try:
                return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
            except Exception as exc:  # noqa: BLE001 - only quota and transient overload errors are retried
                wait = _quota_wait(exc, DEEP_RATE_LIMIT_MAX_WAIT_SECONDS) if _is_quota_error(exc) else None
                if wait is not None and quota_attempt < DEEP_RATE_LIMIT_RETRIES:
                    quota_attempt += 1
                    logger.warning("Gemini per-minute quota hit; waiting %.0fs and retrying (%d/%d). %s",
                                   wait, quota_attempt, DEEP_RATE_LIMIT_RETRIES, _short(exc))
                    time.sleep(wait)
                    continue
                if wait is None and _is_overload_error(exc) and overload_attempt < DEEP_OVERLOAD_RETRIES:
                    delay = _overload_wait(overload_attempt)
                    overload_attempt += 1
                    logger.warning("Gemini overloaded (503/504); waiting %.0fs and retrying (%d/%d). %s",
                                   delay, overload_attempt, DEEP_OVERLOAD_RETRIES, _short(exc))
                    time.sleep(delay)
                    continue
                raise


def _gemini(model: str, google_key: str, effort: str | None, cls: type = ChatGoogleGenerativeAI) -> ChatGoogleGenerativeAI:
    kwargs: dict[str, Any] = {
        "model": model,
        "google_api_key": google_key,
        "max_retries": GEMINI_MAX_RETRIES,
        "timeout": GEMINI_TIMEOUT_SECONDS,
        "callbacks": [UsageTracker(model)],
    }
    if effort:
        kwargs["reasoning_effort"] = effort
    return cls(**kwargs)


# ── Real model construction (cached per key pair) ─────────────────────────────

@lru_cache(maxsize=256)
def _build_models(google_key: str, groq_key: str | None) -> tuple[Any, ...]:
    gemini_main = _gemini(GEMINI_MODEL, google_key, GEMINI_MAIN_REASONING_EFFORT)
    # Same model name but a different effort still needs its own instance, otherwise the
    # "light" (low effort) setting would silently never apply.
    same_model_same_effort = (
        GEMINI_LIGHT_MODEL == GEMINI_MODEL
        and GEMINI_LIGHT_REASONING_EFFORT == GEMINI_MAIN_REASONING_EFFORT
    )
    gemini_light = (
        gemini_main
        if same_model_same_effort
        else _gemini(GEMINI_LIGHT_MODEL, google_key, GEMINI_LIGHT_REASONING_EFFORT)
    )
    gemini_gap = (
        gemini_light
        if GEMINI_GAP_REASONING_EFFORT == GEMINI_LIGHT_REASONING_EFFORT
        else _gemini(GEMINI_LIGHT_MODEL, google_key, GEMINI_GAP_REASONING_EFFORT)
    )
    gemini_reviewer = (
        gemini_main
        if GEMINI_REVIEWER_MODEL == GEMINI_MODEL
        and GEMINI_REVIEWER_REASONING_EFFORT == GEMINI_MAIN_REASONING_EFFORT
        else _gemini(GEMINI_REVIEWER_MODEL, google_key, GEMINI_REVIEWER_REASONING_EFFORT)
    )
    gemini_think = (
        gemini_main
        if GEMINI_THINK_REASONING_EFFORT == GEMINI_MAIN_REASONING_EFFORT
        else _gemini(GEMINI_MODEL, google_key, GEMINI_THINK_REASONING_EFFORT)
    )
    if not groq_key:
        return gemini_main, gemini_light, gemini_gap, gemini_reviewer, gemini_think

    from langchain_groq import ChatGroq

    groq_main = ChatGroq(
        model=GROQ_MODEL,
        api_key=groq_key,
        timeout=GROQ_TIMEOUT_SECONDS,
        callbacks=[UsageTracker(f"groq/{GROQ_MODEL}")],
    )
    groq_light = (
        groq_main
        if GROQ_LIGHT_MODEL == GROQ_MODEL
        else ChatGroq(
            model=GROQ_LIGHT_MODEL,
            api_key=groq_key,
            timeout=GROQ_TIMEOUT_SECONDS,
            callbacks=[UsageTracker(f"groq/{GROQ_LIGHT_MODEL}")],
        )
    )
    return (
        FallbackChatModel(primary=gemini_main, fallback=groq_main),
        FallbackChatModel(primary=gemini_light, fallback=groq_light),
        FallbackChatModel(primary=gemini_gap, fallback=groq_light),
        FallbackChatModel(primary=gemini_reviewer, fallback=groq_main),
        FallbackChatModel(primary=gemini_think, fallback=groq_main),
    )


# Tiers: 0 main, 1 light, 2 gap analyst, 3 reviewer, 4 extended-thinking chat.
# Older/test builders may still return only two or four tiers; keep their existing fallbacks.
_TIER_FALLBACK = {2: 1, 3: 0, 4: 0}


def _resolve(tier: int) -> Any:
    keys = current_keys()
    if not keys.google:
        raise MissingApiKeyError("Gemini")
    models = _build_models(keys.google, keys.groq)
    if tier >= len(models):
        tier = _TIER_FALLBACK.get(tier, 0)
    return models[tier]


class _LazyChatModel:
    """Looks like a chat model, but picks the real one (and its API keys) per call."""

    def __init__(self, tier: int, structured: tuple[tuple[Any, dict], ...] = ()):
        self._tier = tier
        self._structured = structured

    def _model(self) -> Any:
        model = _resolve(self._tier)
        for schema, kwargs in self._structured:
            model = model.with_structured_output(schema, **kwargs)
        return model

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "_LazyChatModel":
        return _LazyChatModel(self._tier, self._structured + ((schema, kwargs),))

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        return self._model().invoke(*args, **kwargs)

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        return await self._model().ainvoke(*args, **kwargs)

    def stream(self, *args: Any, **kwargs: Any):
        return self._model().stream(*args, **kwargs)

    def astream(self, *args: Any, **kwargs: Any):
        return self._model().astream(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._model(), name)


llm = _LazyChatModel(0)
light_llm = _LazyChatModel(1)
gap_llm = _LazyChatModel(2)
review_llm = _LazyChatModel(3)
think_llm = _LazyChatModel(4)


def _deep_override(env_name: str, effort: str | None) -> Any | None:
    """Build an optional Deep Agent model override with the requested reasoning effort."""
    name = os.getenv(env_name, "").strip()
    if not name:
        return None
    keys = current_keys()
    if not keys.google:
        raise MissingApiKeyError("Gemini")
    return _deep_gemini(name, keys.google, effort)


def deep_agent_model(think: bool = False) -> Any:
    """Concrete tool-calling model for the deep-research lead, using the CURRENT request's API key."""
    selected_effort = GEMINI_THINK_REASONING_EFFORT if think else GEMINI_MAIN_REASONING_EFFORT
    override = _deep_override("DEEP_LEAD_MODEL", selected_effort)
    if override is not None:
        return override
    keys = current_keys()
    if not keys.google:
        raise MissingApiKeyError("Gemini")
    return _deep_gemini(GEMINI_MODEL, keys.google, selected_effort)


def deep_subagent_model() -> Any | None:
    """Optional model for parallel researchers; None means inherit the lead model."""
    return _deep_override("DEEP_SUBAGENT_MODEL", GEMINI_MAIN_REASONING_EFFORT)


@lru_cache(maxsize=64)
def _deep_gemini(model: str, google_key: str, effort: str | None) -> ChatGoogleGenerativeAI:
    return _gemini(model, google_key, effort, cls=_PatientGemini)


@lru_cache(maxsize=64)
def _chat_gemini(model: str, google_key: str, effort: str | None) -> ChatGoogleGenerativeAI:
    return _gemini(model, google_key, effort)


def chat_agent_model(think: bool = False) -> Any:
    """Concrete tool-calling chat model for the chat assistant, for the CURRENT request's API keys."""
    keys = current_keys()
    if not keys.google:
        raise MissingApiKeyError("Gemini")
    return _chat_gemini(GEMINI_MODEL, keys.google, GEMINI_THINK_REASONING_EFFORT if think else GEMINI_CHAT_REASONING_EFFORT)


@lru_cache(maxsize=64)
def _chat_groq(model: str, groq_key: str) -> Any:
    from langchain_groq import ChatGroq

    return ChatGroq(model=model, api_key=groq_key, timeout=GROQ_TIMEOUT_SECONDS, callbacks=[UsageTracker(f"groq/{model}")])


def chat_agent_fallback_model() -> Any | None:
    """Groq tool-calling model for the CURRENT request's key, or None when the user has no Groq key."""
    keys = current_keys()
    if not keys.groq:
        return None
    return _chat_groq(GROQ_MODEL, keys.groq)
