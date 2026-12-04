"""LangSmith tracing for the research agent."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
from typing import Any
from uuid import UUID

from app.core.config import APP_VERSION  # importing config also loads .env before LangSmith reads the environment

logger = logging.getLogger("research_agent.observability")

DEFAULT_PROJECT = "research-agent"

_TRUE = {"1", "true", "yes", "on"}

# Provider keys and tokens that must never reach a third-party trace store.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z]{20,}"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"tvly-[0-9A-Za-z_\-]{10,}"), "[REDACTED_TAVILY_KEY]"),
    (re.compile(r"lsv2_[a-zA-Z]{2}_[0-9A-Za-z]{20,}(?:_[0-9A-Za-z]{4,})?"), "[REDACTED_LANGSMITH_KEY]"),
    (re.compile(r"sk-[0-9A-Za-z_\-]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"eyJ[0-9A-Za-z_\-]{8,}\.[0-9A-Za-z_\-]{8,}\.[0-9A-Za-z_\-]{8,}"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)\bbearer\s+[0-9A-Za-z._~+/\-]{16,}=*"), "Bearer [REDACTED]"),
)
_EMAIL = re.compile(r"\b[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}\b")
_SECRET_KEY_NAMES = re.compile(
    r"(?i)(api[_-]?key|secret|passw(or)?d|authorization|credential|private[_-]?key|bearer"
    r"|(access|refresh|id|auth|session|bearer)[_-]?token)"
)
_REDACTED_TOO_DEEP = "[REDACTED: nesting too deep to scrub]"


def _is_secret_key(name: Any) -> bool:
    return isinstance(name, str) and (name.lower() == "token" or bool(_SECRET_KEY_NAMES.search(name)))


def _flag(*names: str) -> bool:
    for name in names:
        value = os.getenv(name)
        if value is not None:
            return value.strip().lower() in _TRUE
    return False


def tracing_enabled() -> bool:
    """True only when tracing is switched on *and* a LangSmith key is present."""
    on = _flag("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2")
    key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    return bool(on and key)


def _redact_text(text: str, *, redact_pii: bool) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    if redact_pii:
        text = _EMAIL.sub("[REDACTED_EMAIL]", text)
    return text


def redact_for_tracing(value: Any, *, redact_pii: bool | None = None, _depth: int = 0) -> Any:
    """Return a copy of `value` that is safe to send to LangSmith."""
    if redact_pii is None:
        redact_pii = _flag("LANGSMITH_REDACT_PII") if os.getenv("LANGSMITH_REDACT_PII") is not None else True
    if _depth > 40:  # pathological nesting: never return the unscrubbed value
        return _REDACTED_TOO_DEEP
    if isinstance(value, str):
        return _redact_text(value, redact_pii=redact_pii)
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
        for key, item in value.items():
            # Whatever is stored under a credential-named key goes, including nested dicts/lists. Numbers, booleans
            # and None carry no secret and are kept (so e.g. a `token_limit: 100` stays readable).
            if _is_secret_key(key) and isinstance(item, (str, bytes, dict, list, tuple)):
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = redact_for_tracing(item, redact_pii=redact_pii, _depth=_depth + 1)
        return cleaned
    if isinstance(value, list):
        return [redact_for_tracing(item, redact_pii=redact_pii, _depth=_depth + 1) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_for_tracing(item, redact_pii=redact_pii, _depth=_depth + 1) for item in value)
    return value


def _hide(_: dict) -> dict:
    return {"redacted": "inputs/outputs hidden (LANGSMITH_HIDE_IO=true)"}


def _hide_every_value(payload: dict) -> dict:
    """Anonymizer for LANGSMITH_HIDE_IO: keeps the keys (the SDK looks up ``error`` in the result), hides the content."""
    return {key: "[hidden: LANGSMITH_HIDE_IO=true]" for key in payload}


_configured = False


def configure_tracing() -> bool:
    """Install the privacy-preserving LangSmith client."""
    global _configured
    if _configured:
        return tracing_enabled()
    _configured = True

    if not tracing_enabled():
        logger.info("LangSmith tracing is off (set LANGSMITH_TRACING=true and LANGSMITH_API_KEY to enable).")
        return False

    os.environ.setdefault("LANGSMITH_PROJECT", DEFAULT_PROJECT)
    try:
        from langsmith.run_trees import get_cached_client

        hide_io = _flag("LANGSMITH_HIDE_IO")
        get_cached_client(
            hide_inputs=_hide if hide_io else redact_for_tracing,
            hide_outputs=_hide if hide_io else redact_for_tracing,
            hide_metadata=redact_for_tracing,
            # Run *errors* are scrubbed only by the anonymizer hook, not by hide_*: an HTTP error can quote a
            # request header or key. Verified against a real client in tests/test_tracing.py.
            anonymizer=_hide_every_value if hide_io else redact_for_tracing,
        )
    except Exception:
        logger.exception("Could not install the privacy filter; LangSmith tracing is DISABLED for this process")
        for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
            os.environ[name] = "false"
        return False

    logger.info(
        "LangSmith tracing ON (project=%s, hide_io=%s, redact_pii=%s)",
        os.environ.get("LANGSMITH_PROJECT"), hide_io, os.getenv("LANGSMITH_REDACT_PII", "true"),
    )
    return True


def _short_hash(value: str | None) -> str | None:
    """Pseudonymous id: stable enough to group one user's traces, not a name."""
    if not value:
        return None
    key = os.getenv("TRACE_HASH_KEY")
    if key:
        return hmac.new(key.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()[:12]
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _model_names() -> dict[str, str]:
    from app.llm import gemini  # local import: keeps this module importable without provider SDKs configured

    return {
        "main_model": gemini.GEMINI_MODEL,
        "light_model": gemini.GEMINI_LIGHT_MODEL,
        "reviewer_model": gemini.GEMINI_REVIEWER_MODEL,
    }


def run_config(
    *,
    request_id: UUID | str,
    owner_id: str | None = None,
    conversation_id: str | None = None,
    streaming: bool = False,
    route: str | None = None,
    run_name: str = "research_agent.request",
    pin_run_id: bool = True,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """RunnableConfig for one user request."""
    config: dict[str, Any] = dict(base or {})
    tags = list(config.get("tags") or [])
    tags += ["research-agent", "stream" if streaming else "request"]
    if route:
        tags.append(f"route:{route}")

    metadata = dict(config.get("metadata") or {})
    metadata.update({
        "request_id": str(request_id),
        "app_version": APP_VERSION,
        "streaming": streaming,
        "user_hash": _short_hash(owner_id),
        "conversation_hash": _short_hash(conversation_id),
        "environment": os.getenv("APP_ENV", "development"),
    })
    try:
        metadata.update(_model_names())
    except Exception:  # pragma: no cover - model names are a nicety, never a requirement
        logger.debug("Could not attach model names to trace metadata", exc_info=True)

    if pin_run_id:
        config["run_id"] = request_id if isinstance(request_id, UUID) else UUID(str(request_id))
    config["run_name"] = run_name
    config["tags"] = tags
    config["metadata"] = {key: value for key, value in metadata.items() if value is not None}
    return config
