"""Per-chat file records. Stores the small markdown source; the file is rebuilt on download."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from typing import Any

from supabase import Client, create_client

from app.core.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL
from app.services.export_service import FORMATS, plain, safe_filename

TABLE = "conversation_files"
LIST_COLUMNS = "id, format, title, filename, created_at"


@lru_cache(maxsize=1)
def _client() -> Client:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured.")
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def _content_hash(fmt: str, markdown: str, sources: list[dict]) -> str:
    payload = json.dumps([fmt, markdown.strip(), [[s["title"], s["url"]] for s in sources]], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_file(owner_id: str, conversation_id: str, fmt: str, title: str, markdown: str, sources: list[dict]) -> dict[str, Any]:
    """Idempotent: the same content in the same chat and format is stored once."""
    if fmt not in FORMATS:
        raise ValueError("Unsupported format.")
    title = " ".join(plain(title).split())[:80] or "Research report"
    content_hash = _content_hash(fmt, markdown, sources)
    table = _client().table(TABLE)
    table.upsert(
        {
            "owner_id": owner_id,
            "conversation_id": conversation_id,
            "format": fmt,
            "title": title,
            "filename": safe_filename(title, fmt),
            "content_hash": content_hash,
            "markdown": markdown,
            "sources": sources,
        },
        on_conflict="conversation_id,format,content_hash",
        ignore_duplicates=True,
    ).execute()
    row = (
        _client().table(TABLE).select(LIST_COLUMNS)
        .eq("conversation_id", conversation_id).eq("format", fmt).eq("content_hash", content_hash)
        .limit(1).execute().data
    )
    return row[0]


def list_files(owner_id: str, conversation_id: str) -> list[dict[str, Any]]:
    return (
        _client().table(TABLE).select(LIST_COLUMNS)
        .eq("owner_id", owner_id).eq("conversation_id", conversation_id)
        .order("created_at", desc=True).limit(200).execute().data
        or []
    )


def get_file(owner_id: str, file_id: str) -> dict[str, Any] | None:
    rows = (
        _client().table(TABLE).select("id, format, title, filename, markdown, sources")
        .eq("owner_id", owner_id).eq("id", file_id).limit(1).execute().data
    )
    return rows[0] if rows else None


def delete_file(owner_id: str, file_id: str) -> bool:
    rows = _client().table(TABLE).delete().eq("owner_id", owner_id).eq("id", file_id).execute().data
    return bool(rows)
