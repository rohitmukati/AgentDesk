from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig

logger = logging.getLogger("research_agent.progress")


class RunCancelled(Exception):
    """Raised from the progress callback when the user pressed Stop, to unwind the workflow."""


_ALLOWED_FIELDS = {
    "tool",
    "query",
    "result_count",
    "domain_count",
    "results",
    "question_count",
    "query_count",
    "covered_count",
    "unanswered_count",
    "follow_up_count",
    "source_count",
    "word_count",
    "attempt",
    "round",
    "approval_id",
    "call_id",
    "tool_name",
    "arguments",
    "preview",
}


def emit_activity(
    config: RunnableConfig | None,
    *,
    activity_id: str,
    stage: str,
    title: str,
    detail: str = "",
    status: str = "info",
    **metadata: Any,
) -> None:
    configurable = (config or {}).get("configurable") or {}
    callback = configurable.get("progress_callback")
    if not callable(callback):
        return

    event: dict[str, Any] = {
        "id": activity_id,
        "stage": stage,
        "title": title,
        "detail": detail[:1200],
        "status": status,
    }
    for key in _ALLOWED_FIELDS:
        value = metadata.get(key)
        if value is not None:
            event[key] = value

    try:
        callback(event)
    except RunCancelled:
        raise
    except Exception:
        logger.exception("Could not publish agent activity event")
