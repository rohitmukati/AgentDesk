"""Storage, validation and lookup of user-supplied provider API keys (bring-your-own-key)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

import httpx
from supabase import Client, create_client

from app.core.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL
from app.core.crypto import decrypt_secret, encrypt_secret

logger = logging.getLogger("research_agent.api_keys")

TABLE = "user_api_keys"
PROVIDERS = ("google", "groq", "tavily")
REQUIRED_PROVIDERS = ("google", "tavily")
PROVIDER_LABELS = {"google": "Google Gemini", "groq": "Groq", "tavily": "Tavily"}


class KeyRejected(ValueError):
    """The provider said the key is invalid."""


@lru_cache(maxsize=1)
def _client() -> Client:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured.")
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def _hint(api_key: str) -> str:
    return "…" + api_key[-4:] if len(api_key) > 8 else "••••"


def list_status(owner_id: str) -> list[dict[str, Any]]:
    """Per-provider status. Never returns the key itself — only a 4-character hint."""
    rows = (
        _client().table(TABLE).select("provider, key_hint, updated_at").eq("owner_id", owner_id).execute().data
        or []
    )
    by_provider = {row["provider"]: row for row in rows}
    return [
        {
            "provider": provider,
            "label": PROVIDER_LABELS[provider],
            "required": provider in REQUIRED_PROVIDERS,
            "configured": provider in by_provider,
            "hint": by_provider.get(provider, {}).get("key_hint"),
            "updated_at": by_provider.get(provider, {}).get("updated_at"),
        }
        for provider in PROVIDERS
    ]


def save_key(owner_id: str, provider: str, api_key: str) -> None:
    _client().table(TABLE).upsert(
        {
            "owner_id": owner_id,
            "provider": provider,
            "encrypted_key": encrypt_secret(api_key),
            "key_hint": _hint(api_key),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        on_conflict="owner_id,provider",
    ).execute()


def delete_key(owner_id: str, provider: str) -> None:
    _client().table(TABLE).delete().eq("owner_id", owner_id).eq("provider", provider).execute()


def load_user_keys(owner_id: str) -> dict[str, str]:
    """Decrypted keys of this user. Lookup problems are logged and treated as 'no keys'."""
    try:
        rows = _client().table(TABLE).select("provider, encrypted_key").eq("owner_id", owner_id).execute().data or []
    except Exception:
        logger.warning("Could not load user API keys; continuing without them", exc_info=True)
        return {}
    keys: dict[str, str] = {}
    for row in rows:
        try:
            plaintext = decrypt_secret(row["encrypted_key"])
        except Exception:
            logger.warning("API key encryption is not configured; ignoring stored keys")
            return {}
        if plaintext and row.get("provider") in PROVIDERS:
            keys[row["provider"]] = plaintext
    return keys


# ── Live validation (best effort: only a definite auth failure rejects the key) ─

def validate_key(provider: str, api_key: str) -> None:
    try:
        with httpx.Client(timeout=10.0) as http:
            if provider == "google":
                response = http.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    headers={"x-goog-api-key": api_key},
                    params={"pageSize": 1},
                )
                invalid = response.status_code in (400, 401, 403)
            elif provider == "groq":
                response = http.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                invalid = response.status_code in (401, 403)
            else:  # tavily
                response = http.post(
                    "https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"query": "ping", "max_results": 1},
                )
                invalid = response.status_code in (401, 403)
    except httpx.HTTPError:
        logger.info("Could not reach %s to validate the key; saving without validation", provider)
        return
    if invalid:
        raise KeyRejected(f"{PROVIDER_LABELS[provider]} rejected this API key. Check it and try again.")
