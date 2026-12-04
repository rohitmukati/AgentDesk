"""The function under test: one user message in, one structured outcome out."""
from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

from app.api.schemas import AgentRequest
from app.core.request_keys import set_request_keys
from app.llm.usage import UsageSession, begin_usage_session, end_usage_session
from app.observability import configure_tracing
from app.services.agent_service import _run_main_agent_once

USAGE_FIELDS = (
    "total_calls", "input_tokens", "output_tokens", "total_tokens", "tokens_complete",
    "search_count", "rewrite_attempts", "fallback_used",
)


def _usage(session: UsageSession, elapsed_ms: int) -> dict[str, Any]:
    report = session.report(elapsed_ms)
    return {field: report.get(field) for field in USAGE_FIELDS}


def run_agent(inputs: dict[str, Any]) -> dict[str, Any]:
    """Run one example. Never raises: a crash becomes an `error` output so one bad example cannot sink the experiment."""
    configure_tracing()
    set_request_keys(None)  # use the server's .env keys, as scripts and tests do
    query = str(inputs["query"])
    context = str(inputs.get("conversation_context", "") or "")

    session = UsageSession()
    token = begin_usage_session(session)
    started = time.perf_counter()
    outcome: dict[str, Any] = {
        "route": None, "final_response": "", "sources": [], "evidence": [],
        "research_attempts": 0, "review_approved": None, "error": None,
        "engine_used": None,
    }
    try:
        request = AgentRequest(query=query, research_mode="deep" if inputs.get("research_mode") == "deep" else "chat")
        result = _run_main_agent_once(
            request, "eval", str(uuid4()), context, uuid4(), slot_claimed=True)  # evals are not metered
        outcome["route"] = result.get("route") or "chat"
        outcome.update(
            final_response=str(result.get("final_response", "") or "").strip(),
            sources=[{"title": s.get("title", ""), "url": s.get("url", "")} for s in result.get("sources", []) or []],
            evidence=[
                {"title": e.get("title", ""), "url": e.get("url", ""), "content": e.get("content", "")}
                for e in result.get("evidence", []) or []
            ],
            research_attempts=int(result.get("research_attempts", 0) or 0),
            review_approved=result.get("review_approved"),
            engine_used=result.get("engine_used"),
        )
    except Exception as exc:  # noqa: BLE001 - recorded, scored as a failure by the error_free evaluator
        outcome["error"] = f"{type(exc).__name__}: {str(exc)[:400]}"
    finally:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        outcome["elapsed_s"] = round(elapsed_ms / 1000, 2)
        outcome["usage"] = _usage(session, elapsed_ms)
        end_usage_session(token)
    return outcome
