"""Per-request provider API keys."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass

from app.core import config


class MissingApiKeyError(RuntimeError):
    def __init__(self, provider: str):
        super().__init__(f"No {provider} API key is available for this request.")
        self.provider = provider


@dataclass(frozen=True, repr=False)
class ProviderKeys:
    google: str | None = None
    groq: str | None = None
    tavily: str | None = None

    def __repr__(self) -> str:  # never leak secrets into logs / tracebacks
        return "ProviderKeys(<redacted>)"


_current: ContextVar[ProviderKeys | None] = ContextVar("provider_keys", default=None)


def set_request_keys(keys: ProviderKeys | None) -> None:
    _current.set(keys)


def server_keys() -> ProviderKeys:
    return ProviderKeys(
        google=config.GOOGLE_API_KEY or None,
        groq=config.GROQ_API_KEY or None,
        tavily=config.TAVILY_API_KEY or None,
    )


def current_keys() -> ProviderKeys:
    """Keys for this request; scripts / background code with no request fall back to the server's .env keys."""
    return _current.get() or server_keys()
