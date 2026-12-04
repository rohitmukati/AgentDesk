"""Attach end-user feedback to the exact LangSmith run that produced an answer."""
from __future__ import annotations

import logging
import uuid
from typing import Any, Literal
from uuid import UUID

from langsmith.utils import LangSmithConflictError

from app.observability.tracing import _short_hash, redact_for_tracing, tracing_enabled

logger = logging.getLogger("research_agent.observability.feedback")

FEEDBACK_KEY = "user_score"
_NAMESPACE = uuid.UUID("0b5f6c1e-84a4-4c4b-9d0e-2a6f3f0c9e11")
MAX_COMMENT_CHARS = 500


def feedback_id(request_id: UUID | str, owner_id: str) -> uuid.UUID:
    """Stable id: the same user rating the same answer always addresses the same feedback record."""
    return uuid.uuid5(_NAMESPACE, f"{request_id}:{owner_id}:{FEEDBACK_KEY}")


def permission_hint(exc: BaseException) -> str:
    """A short explanation when a LangSmith call failed because the API key is not allowed to do it (401/403)."""
    text = f"{type(exc).__name__} {exc}"
    if any(marker in text for marker in ("LangSmithAuthError", "401", "403", "Forbidden", "Unauthorized")):
        return ("the LANGSMITH_API_KEY was rejected for this action; a tracing-only key cannot write feedback, "
                "datasets or experiments, so use a key with the needed access")
    return ""


def _client() -> Any:
    from langsmith.run_trees import get_cached_client  # the scrubbing client installed by configure_tracing()

    return get_cached_client()


def record_feedback(
    *,
    request_id: UUID | str,
    owner_id: str,
    vote: Literal["up", "down"],
    comment: str | None = None,
) -> bool:
    """Write the vote to LangSmith. Returns True if it was recorded, False if tracing is off or LangSmith failed."""
    if not tracing_enabled():
        return False

    score = 1.0 if vote == "up" else 0.0
    text = redact_for_tracing((comment or "").strip()[:MAX_COMMENT_CHARS]) or None
    fid = feedback_id(request_id, owner_id)
    try:
        client = _client()
        try:
            client.create_feedback(
                run_id=str(request_id), key=FEEDBACK_KEY, score=score, comment=text,
                feedback_id=fid, feedback_source_type="api",
                source_info={"user_hash": _short_hash(owner_id)}, stop_after_attempt=2,
            )
        except LangSmithConflictError:  # HTTP 409: this user already rated this answer, so change the vote
            client.update_feedback(fid, score=score, comment=text)
        return True
    except Exception as exc:
        hint = permission_hint(exc)
        logger.warning("Could not record feedback for request %s%s", request_id, f" ({hint})" if hint else "", exc_info=True)
        return False
