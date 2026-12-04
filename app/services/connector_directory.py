"""Curated list of MCP servers users can add with one click (and, optionally, the only ones they may add)."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.services.connector_oauth_urls import same_server

logger = logging.getLogger("research_agent.connectors")
DEFAULT_FILE = Path(__file__).resolve().parent.parent / "data" / "connector_directory.json"


def directory_only() -> bool:
    return os.getenv("MCP_DIRECTORY_ONLY", "false").strip().lower() in {"1", "true", "yes"}


def load() -> list[dict[str, Any]]:
    path = Path(os.getenv("MCP_DIRECTORY_FILE") or DEFAULT_FILE)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Connector directory %s could not be read", path)
        return []
    entries = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("server_url") or "")
        if urlsplit(url).scheme != "https" or not item.get("name"):
            continue
        entries.append({
            "id": str(item.get("id") or item["name"])[:60], "name": str(item["name"])[:60],
            "description": str(item.get("description") or "")[:300], "server_url": url,
            "auth_type": item.get("auth_type") if item.get("auth_type") in ("none", "bearer", "oauth") else "none",
        })
    return entries


def is_allowed(server_url: str) -> bool:
    return (not directory_only()) or any(same_server(server_url, e["server_url"]) for e in load())
