"""Request-scoped LLM usage reporting with backward-compatible process counters."""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from langchain_core.callbacks import BaseCallbackHandler

logger = logging.getLogger("research_agent.usage")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s [LLM usage] %(message)s", "%H:%M:%S"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

_lock = threading.Lock()
_totals = {"calls": 0, "input": 0, "output": 0, "reasoning": 0}
_current_session: contextvars.ContextVar[UsageSession | None] = contextvars.ContextVar(
    "research_agent_usage_session", default=None
)
_current_step: contextvars.ContextVar[str] = contextvars.ContextVar("research_agent_usage_step", default="agent")


def snapshot() -> dict[str, int]:
    """Legacy process-wide counters retained for existing diagnostics/tests."""
    with _lock:
        return dict(_totals)


def log_run_summary(label: str, before: dict[str, int]) -> dict[str, int]:
    """Log what happened since `before` (a snapshot()) and return the difference."""
    now = snapshot()
    used = {key: now[key] - before.get(key, 0) for key in now}
    logger.info(
        "%s TOTAL: %d LLM calls, %s input tokens, %s output tokens (of which %s reasoning)",
        label, used["calls"], f"{used['input']:,}", f"{used['output']:,}", f"{used['reasoning']:,}",
    )
    return used


def _aggregate_calls(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate provider-reported values without treating missing values as zero."""
    count = len(calls)
    known_input = [call for call in calls if call.get("input_tokens") is not None]
    known_output = [call for call in calls if call.get("output_tokens") is not None]
    known_reasoning = [call for call in calls if call.get("reasoning_tokens") is not None]
    reasoning_reported = [
        call for call in known_reasoning
        if call.get("reasoning_tokens_source") != "derived_from_total"
    ]
    reasoning_derived = [
        call for call in known_reasoning
        if call.get("reasoning_tokens_source") == "derived_from_total"
    ]

    input_tokens = sum(int(call["input_tokens"] or 0) for call in known_input)
    output_tokens = sum(int(call["output_tokens"] or 0) for call in known_output)
    reasoning_tokens = (
        sum(int(call["reasoning_tokens"] or 0) for call in known_reasoning)
        if known_reasoning else None
    )

    # Prefer the provider's declared total (Gemini can include tool-use prompt tokens);
    # otherwise derive it only when both input and output counts are known for that call.
    known_totals: list[int] = []
    reported_total_calls = 0
    for call in calls:
        total = call.get("total_tokens")
        if total is not None:
            known_totals.append(max(0, int(total)))
            reported_total_calls += 1
        elif call.get("input_tokens") is not None and call.get("output_tokens") is not None:
            known_totals.append(max(0, int(call["input_tokens"] or 0)) + max(0, int(call["output_tokens"] or 0)))

    input_complete = len(known_input) == count
    output_complete = len(known_output) == count
    reasoning_complete = len(known_reasoning) == count
    total_complete = len(known_totals) == count
    return {
        "total_calls": count,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        # Reasoning tokens are already part of standardized output_tokens; never add twice.
        "total_tokens": sum(known_totals),
        "reasoning_tokens": reasoning_tokens,
        "input_tokens_reported_calls": len(known_input),
        "output_tokens_reported_calls": len(known_output),
        "reasoning_tokens_reported_calls": len(reasoning_reported),
        "reasoning_tokens_derived_calls": len(reasoning_derived),
        "total_tokens_reported_calls": reported_total_calls,
        "total_tokens_known_calls": len(known_totals),
        "input_tokens_complete": input_complete,
        "output_tokens_complete": output_complete,
        "total_tokens_complete": total_complete,
        "tokens_complete": input_complete and output_complete,
        "reasoning_tokens_complete": reasoning_complete,
        # Individual calls may run in parallel, so this sum can exceed wall time.
        "llm_elapsed_ms": sum(max(0, int(call.get("duration_ms", 0) or 0)) for call in calls),
    }


def _format_known_metric(value: int | None, complete: bool) -> str:
    if value is None:
        return "not provided"
    rendered = f"{value:,}"
    return rendered if complete else f"{rendered} known (partial)"


@dataclass
class UsageSession:
    """Mutable, concurrency-safe usage for a single incoming user prompt."""
    started_at: float = field(default_factory=time.perf_counter)
    calls: list[dict[str, Any]] = field(default_factory=list)
    search_count: int = 0
    rewrite_attempts: int = 0
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _next_sequence: int = 0

    def begin_call(self, step: str) -> int:
        with self._lock:
            self._next_sequence += 1
            return self._next_sequence

    def checkpoint(self) -> int:
        """Return a request-local sequence checkpoint for scoped logging."""
        with self._lock:
            return self._next_sequence

    def calls_since(self, checkpoint: int = 0) -> list[dict[str, Any]]:
        """Return recorded calls after a sequence checkpoint."""
        with self._lock:
            return [
                dict(call)
                for call in sorted(self.calls, key=lambda item: item.get("sequence", 0))
                if int(call.get("sequence", 0) or 0) > int(checkpoint)
            ]

    def record_call(self, call: dict[str, Any]) -> None:
        with self._lock:
            self._next_sequence = max(self._next_sequence, int(call.get("sequence", 0) or 0))
            self.calls.append(dict(call))

    def record_search(self) -> None:
        with self._lock:
            self.search_count += 1

    def record_rewrite(self) -> None:
        with self._lock:
            self.rewrite_attempts += 1

    def report(self, total_elapsed_ms: int | None = None) -> dict[str, Any]:
        with self._lock:
            calls = [dict(call) for call in sorted(self.calls, key=lambda call: call.get("sequence", 0))]
            searches = self.search_count
            rewrites = self.rewrite_attempts
        return {
            "recorded": True,
            "calls": calls,
            **_aggregate_calls(calls),
            "search_count": searches,
            "rewrite_attempts": rewrites,
            "fallback_used": any(bool(call.get("fallback")) for call in calls),
            "total_elapsed_ms": max(
                0,
                int(total_elapsed_ms if total_elapsed_ms is not None else (time.perf_counter() - self.started_at) * 1000),
            ),
        }


def log_session_summary(label: str, session: UsageSession, checkpoint: int = 0) -> dict[str, Any]:
    """Log calls from one request session, independently of other concurrent requests."""
    totals = _aggregate_calls(session.calls_since(checkpoint))
    logger.info(
        "%s: %d tracked LLM calls; input %s; output %s; reasoning %s (%d direct, %d derived); total tokens %s%s; summed call time %dms",
        label,
        totals["total_calls"],
        _format_known_metric(
            totals["input_tokens"] if totals["input_tokens_reported_calls"] else None,
            totals["input_tokens_complete"],
        ),
        _format_known_metric(
            totals["output_tokens"] if totals["output_tokens_reported_calls"] else None,
            totals["output_tokens_complete"],
        ),
        _format_known_metric(
            totals["reasoning_tokens"] if totals["reasoning_tokens_reported_calls"] or totals["reasoning_tokens_derived_calls"] else None,
            totals["reasoning_tokens_complete"],
        ),
        totals["reasoning_tokens_reported_calls"],
        totals["reasoning_tokens_derived_calls"],
        _format_known_metric(
            totals["total_tokens"] if totals["total_tokens_known_calls"] else None,
            totals["total_tokens_complete"],
        ),
        "" if totals["total_tokens_complete"] else " (partial)",
        totals["llm_elapsed_ms"],
    )
    return totals


def current_session() -> UsageSession | None:
    return _current_session.get()


def begin_usage_session(session: UsageSession | None = None):
    """Set the active prompt session and return its ContextVar token for later reset."""
    return _current_session.set(session or UsageSession())


def end_usage_session(token) -> None:
    _current_session.reset(token)


@contextmanager
def usage_step(step: str) -> Iterator[None]:
    token = _current_step.set(step)
    try:
        yield
    finally:
        _current_step.reset(token)


def record_search() -> None:
    session = current_session()
    if session is not None:
        session.record_search()


def record_rewrite() -> None:
    session = current_session()
    if session is not None:
        session.record_rewrite()


def record_manual_call(
    model_name: str,
    response: Any = None,
    *,
    duration_ms: int,
    fallback: bool = False,
    error: BaseException | None = None,
) -> None:
    """Record provider calls made internally by FallbackChatModel's low-level _generate methods."""
    session = current_session()
    step = _current_step.get()
    usage = _reported_usage(response, model_name) if error is None else {
        "input_tokens": None, "output_tokens": None, "reasoning_tokens": None,
        "reasoning_tokens_source": "missing", "total_tokens": None,
    }
    legacy = _usage_from_result(response, model_name) if error is None else {"input": 0, "output": 0, "reasoning": 0}
    if error is None and usage.get("reasoning_tokens") is None:
        logger.info("%s [%s]: provider did not return reasoning-token usage metadata", model_name, step)
    with _lock:
        _totals["calls"] += 1
        for key, value in legacy.items():
            _totals[key] += value
    if session is not None:
        sequence = session.begin_call(step)
        session.record_call({
            "sequence": sequence,
            "step": step,
            "model": model_name,
            **usage,
            "duration_ms": max(0, int(duration_ms)),
            "fallback": bool(fallback),
            "status": "error" if error is not None else "success",
        })


def _generation_items(response: Any):
    """Yield generation objects from either ChatResult or LLMResult shapes."""
    for item in getattr(response, "generations", None) or []:
        if getattr(item, "message", None) is not None:
            yield item
            continue
        if isinstance(item, (list, tuple)):
            for generation in item:
                if getattr(generation, "message", None) is not None:
                    yield generation


def _usage_from_result(response: Any, model_name: str | None = None) -> dict[str, int]:
    """Legacy counters, kept consistent with the request-scoped parser."""
    usage = _reported_usage(response, model_name)
    return {
        "input": int(usage.get("input_tokens") or 0),
        "output": int(usage.get("output_tokens") or 0),
        "reasoning": int(usage.get("reasoning_tokens") or 0),
    }


def _reported_usage(response: Any, model_name: str | None = None) -> dict[str, Any]:
    """Read provider-reported usage across normalized and raw LangChain metadata shapes."""
    input_values: list[int] = []
    output_values: list[int] = []
    reasoning_values: list[int] = []
    total_values: list[int] = []

    input_keys = ("input_tokens", "prompt_tokens", "prompt_token_count", "promptTokenCount")
    total_keys = ("total_tokens", "total_token_count", "totalTokenCount")
    output_keys = (
        "output_tokens", "completion_tokens", "candidates_token_count",
        "candidatesTokenCount", "candidate_tokens", "generation_tokens",
    )
    reasoning_keys = (
        "reasoning", "reasoning_tokens", "thoughts_token_count", "thoughtsTokenCount",
        "thought_tokens", "reasoningTokens",
    )

    def _mapping(value: Any) -> dict[str, Any] | None:
        return value if isinstance(value, dict) else None

    def _first_number(candidates: list[dict[str, Any] | None], keys: tuple[str, ...]) -> int | None:
        for candidate in candidates:
            if not candidate:
                continue
            for key in keys:
                if key in candidate and candidate[key] is not None:
                    try:
                        return int(candidate[key] or 0)
                    except (TypeError, ValueError):
                        continue
        return None

    for generation in _generation_items(response):
        message = getattr(generation, "message", None)
        if message is None:
            continue

        response_metadata = _mapping(getattr(message, "response_metadata", None)) or {}
        additional = _mapping(getattr(message, "additional_kwargs", None)) or {}
        normalized = _mapping(getattr(message, "usage_metadata", None))
        generation_info = _mapping(getattr(generation, "generation_info", None)) or {}
        candidates = [
            normalized,
            _mapping(response_metadata.get("usage_metadata")),
            _mapping(response_metadata.get("token_usage")),
            _mapping(response_metadata.get("usage")),
            _mapping(additional.get("usage_metadata")),
            _mapping(additional.get("token_usage")),
            _mapping(generation_info.get("usage_metadata")),
            _mapping(generation_info.get("token_usage")),
            response_metadata,
            additional,
            generation_info,
        ]

        input_value = _first_number(candidates, input_keys)
        output_value = _first_number(candidates, output_keys)
        total_value = _first_number(candidates, total_keys)
        if input_value is not None:
            input_values.append(input_value)
        if output_value is not None:
            output_values.append(output_value)
        if total_value is not None:
            total_values.append(total_value)

        reasoning_value = _first_number(candidates, reasoning_keys)
        if reasoning_value is None:
            # Normalized OpenAI-style metadata commonly nests reasoning inside one of these.
            for candidate in candidates:
                if not candidate:
                    continue
                detail = _mapping(candidate.get("output_token_details")) or _mapping(
                    candidate.get("completion_tokens_details")
                ) or _mapping(candidate.get("candidates_token_details"))
                if detail:
                    reasoning_value = _first_number([detail], reasoning_keys + ("thoughts",))
                    if reasoning_value is not None:
                        break
        if reasoning_value is not None:
            reasoning_values.append(reasoning_value)
    llm_output = _mapping(getattr(response, "llm_output", None)) or {}
    token_usage = (
        _mapping(llm_output.get("token_usage"))
        or _mapping(llm_output.get("usage"))
        or _mapping(llm_output.get("usage_metadata"))
    )
    if token_usage:
        if not input_values:
            value = _first_number([token_usage], input_keys)
            if value is not None:
                input_values.append(value)
        if not output_values:
            value = _first_number([token_usage], output_keys)
            if value is not None:
                output_values.append(value)
        if not total_values:
            value = _first_number([token_usage], total_keys)
            if value is not None:
                total_values.append(value)
        if not reasoning_values:
            value = _first_number([token_usage], reasoning_keys)
            if value is None:
                details = _mapping(token_usage.get("output_token_details")) or _mapping(
                    token_usage.get("completion_tokens_details")
                ) or _mapping(token_usage.get("candidates_token_details"))
                if details:
                    value = _first_number([details], reasoning_keys + ("thoughts",))
            if value is not None:
                reasoning_values.append(value)

    input_total = sum(input_values) if input_values else None
    output_total = sum(output_values) if output_values else None
    total_total = sum(total_values) if total_values else None
    reasoning_total = sum(reasoning_values) if reasoning_values else None
    reasoning_source = "provider" if reasoning_total is not None else "missing"

    if (
        reasoning_total is None
        and model_name
        and "gemini" in model_name.lower()
        and input_total is not None
        and output_total is not None
        and total_total is not None
        and total_total >= input_total + output_total
    ):
        reasoning_total = total_total - input_total - output_total
        reasoning_source = "derived_from_total"
        # The adapter excludes thoughts from output_tokens when it cannot see the direct
        # thoughts field. Fold the exactly recovered remainder back into standardized output.
        output_total += reasoning_total

    return {
        "input_tokens": input_total,
        "output_tokens": output_total,
        "reasoning_tokens": reasoning_total,
        "reasoning_tokens_source": reasoning_source,
        "total_tokens": total_total,
    }


class UsageTracker(BaseCallbackHandler):
    """LangChain callback that records provider usage in both legacy and request-scoped counters."""

    def __init__(self, model_name: str):
        self.model_name = model_name
        self._active: dict[str, dict[str, Any]] = {}
        self._active_lock = threading.Lock()

    def _start(self, run_id: Any) -> None:
        session = current_session()
        step = _current_step.get()
        sequence = session.begin_call(step) if session is not None else 0
        state = {
            "started_at": time.perf_counter(),
            "started_ns": time.monotonic_ns(),
            "step": step,
            "sequence": sequence,
            "session": session,
        }
        with self._active_lock:
            self._active[str(run_id)] = state

    def on_llm_start(self, serialized: dict[str, Any], prompts: list[str], *, run_id: Any, **kwargs: Any) -> None:
        self._start(run_id)

    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[list[Any]], *, run_id: Any, **kwargs: Any) -> None:
        self._start(run_id)

    def _finish(self, run_id: Any, response: Any = None, error: BaseException | None = None) -> None:
        with self._active_lock:
            state = self._active.pop(str(run_id), None)
        if state is None:
            session = current_session()
            state = {
                "started_at": time.perf_counter(),
                "started_ns": time.monotonic_ns(),
                "step": _current_step.get(),
                "sequence": session.begin_call(_current_step.get()) if session is not None else 0,
                "session": session,
            }
        elapsed_ms = max(0, int((time.perf_counter() - state["started_at"]) * 1000))
        session: UsageSession | None = state.get("session")
        if session is None:
            # Some third-party callbacks dispatch through a context that doesn't preserve
            # ContextVars; recover the active prompt when the callback finishes in its context.
            session = current_session()
            if session is not None:
                state["session"] = session
                if state.get("step") == "agent":
                    state["step"] = _current_step.get()
                if not state.get("sequence"):
                    state["sequence"] = session.begin_call(state["step"])
        if error is None:
            usage = _reported_usage(response, self.model_name)
            legacy = _usage_from_result(response, self.model_name)
            if usage.get("reasoning_tokens") is None:
                logger.info(
                    "%s [%s]: provider did not return reasoning-token usage metadata",
                    self.model_name, state["step"],
                )
            with _lock:
                _totals["calls"] += 1
                for key, value in legacy.items():
                    _totals[key] += value
            logger.info(
                "%s [%s]: input %s / output %s / reasoning %s, %dms",
                self.model_name, state["step"],
                _format_known_metric(usage.get("input_tokens"), usage.get("input_tokens") is not None),
                _format_known_metric(usage.get("output_tokens"), usage.get("output_tokens") is not None),
                _format_known_metric(usage.get("reasoning_tokens"), usage.get("reasoning_tokens") is not None),
                elapsed_ms,
            )
            status = "success"
        else:
            usage = {
                "input_tokens": None, "output_tokens": None, "reasoning_tokens": None,
                "reasoning_tokens_source": "missing", "total_tokens": None,
            }
            with _lock:
                _totals["calls"] += 1
            logger.warning("%s [%s] failed after %dms: %s", self.model_name, state["step"], elapsed_ms, type(error).__name__)
            status = "error"
        if session is not None:
            session.record_call({
                "sequence": state.get("sequence", 0),
                "step": state.get("step") or "agent",
                "model": self.model_name,
                **usage,
                "duration_ms": elapsed_ms,
                "fallback": self.model_name.lower().startswith("groq/") or "/groq/" in self.model_name.lower(),
                "status": status,
            })

    def on_llm_end(self, response: Any, *, run_id: Any, **kwargs: Any) -> None:
        self._finish(run_id, response=response)

    def on_llm_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        self._finish(run_id, error=error)
