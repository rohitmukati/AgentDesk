"""Turn raw model/provider exceptions into short, friendly messages."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FriendlyError:
    kind: str          # machine-readable category
    message: str       # shown to the user in the UI
    log_line: str      # one short line for the terminal
    known: bool        # False -> caller should log the full traceback


def _chain_text(exc: BaseException) -> str:
    """Text of the exception and everything it was raised from, lower-cased."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(parts) < 6:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}: {current}")
        current = current.__cause__ or current.__context__
    return "\n".join(parts).lower()


def _retry_hint(text: str) -> str | None:
    """'retry in 21h56m0.15s' / 'retry in 9.9s' -> '~22 hours' / '~10 seconds'."""
    match = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", text)
    if not match or not any(match.groups()):
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = float(match.group(3) or 0)
    total = hours * 3600 + minutes * 60 + seconds
    if total >= 5400:
        return f"about {round(total / 3600)} hours"
    if total >= 90:
        return f"about {round(total / 60)} minutes"
    return f"about {max(1, round(total))} seconds"


def _has(text: str, *needles: str) -> bool:
    return any(needle in text for needle in needles)


def describe_llm_error(exc: BaseException) -> FriendlyError:
    text = _chain_text(exc)
    retry = _retry_hint(text)

    if "missingapikeyerror" in text or _has(text, "no gemini api key", "missing api key"):
        return FriendlyError(
            "missing_key",
            "No Gemini API key is set. Add one under profile menu → API keys, or set GOOGLE_API_KEY in the server's .env file.",
            "Gemini API key missing",
            True,
        )

    if _has(text, "api key not valid", "api_key_invalid", "unauthenticated", "invalid api key", "401 ", "permission_denied"):
        return FriendlyError(
            "invalid_key",
            "The Gemini API key was rejected. Check the key in profile menu → API keys (and GOOGLE_API_KEY in .env), or create a new one in Google AI Studio.",
            "API key rejected by provider (401/403)",
            True,
        )

    if _has(text, "no longer available", "not_found", "model not found", "is not found for api version", "googlemodelnotfounderror"):
        return FriendlyError(
            "model_unavailable",
            "The configured Gemini model is not available for this API key. Pick another model in GEMINI_MODEL / GEMINI_LIGHT_MODEL (.env) and restart the server.",
            "Configured model not available (404)",
            True,
        )

    quota = _has(text, "429", "resource_exhausted", "quota", "rate limit", "rate_limit", "too many requests")
    daily = _has(text, "per day", "perday", "requests per day", "daily")
    both_failed = "fallback model also failed" in text or "fallback skipped" in text
    fallback_too_big = _has(text, "413", "request too large", "payload too large", "fallback skipped")

    if quota and daily:
        wait = f" It should reset in {retry}." if retry else ""
        extra = (
            " The backup model (Groq) could not take this request either because it was too large for its limit."
            if fallback_too_big else ""
        )
        return FriendlyError(
            "daily_quota",
            "The Gemini free-tier daily quota is used up." + wait + extra
            + " You can try another Gemini model in .env, wait for the reset, or enable billing in Google AI Studio.",
            f"Gemini daily quota exhausted (retry {retry or 'unknown'}); fallback={'too large' if fallback_too_big else 'unavailable/failed'}",
            True,
        )

    if quota and both_failed:
        return FriendlyError(
            "rate_limited",
            "The AI providers are rate-limiting requests right now (Gemini and the Groq backup both refused). Wait about a minute and send the request again.",
            "Gemini and Groq both rate-limited",
            True,
        )

    if quota:
        wait = f" Try again in {retry}." if retry else " Try again in a minute."
        return FriendlyError(
            "rate_limited",
            "The AI provider is rate-limiting requests." + wait,
            f"Rate limited (retry {retry or 'unknown'})",
            True,
        )

    if _has(text, "503", "unavailable", "high demand", "overloaded", "502", "504", "deadline_exceeded", "deadline exceeded"):
        return FriendlyError(
            "overloaded",
            "The AI model is overloaded right now. Please try again in a minute, or switch GEMINI_MODEL in .env.",
            "Provider overloaded (5xx)",
            True,
        )

    if _has(text, "timeout", "timed out", "readtimeout", "connecttimeout"):
        return FriendlyError(
            "timeout",
            "The AI model took too long to respond. Please try again; if it keeps happening, check your internet connection or switch GEMINI_MODEL in .env.",
            "Provider timeout",
            True,
        )

    if _has(text, "connecterror", "connection error", "name or service not known", "getaddrinfo failed", "network is unreachable"):
        return FriendlyError(
            "network",
            "Could not reach the AI service. Check your internet connection (or VPN/firewall) and try again.",
            "Network error reaching provider",
            True,
        )

    return FriendlyError(
        "unknown",
        "Something went wrong while processing this request. Please try again. If it keeps happening, check the server terminal.",
        "Unclassified error",
        False,
    )