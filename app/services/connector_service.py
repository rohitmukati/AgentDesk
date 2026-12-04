"""Storage and lifecycle of a user's MCP connectors (Supabase table `mcp_connectors`)."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from supabase import Client, create_client

from app.core.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL
from app.core.crypto import decrypt_secret, encrypt_secret
from app.services import connector_guard
from app.services.connector_runtime import ConnectorSession
from app.services.mcp_client import McpError, McpHttpClient

logger = logging.getLogger("research_agent.connectors")
TABLE = "mcp_connectors"
AUTH_TYPES = ("none", "bearer", "oauth")


class ConnectorError(ValueError):
    """A user-facing problem (bad input, limit reached, not found)."""


def max_connectors() -> int:
    try:
        return max(1, int(os.getenv("MCP_MAX_CONNECTORS_PER_USER", "10")))
    except ValueError:
        return 10


@lru_cache(maxsize=1)
def _client() -> Client:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured.")
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def effective_tools(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Tools this connector may use: an explicit user choice wins, otherwise only read-only tools are on."""
    overrides = row.get("tool_overrides") or {}
    approvals = row.get("tool_approvals") or {}
    result = []
    for tool in row.get("tools_cache") or []:
        enabled = overrides.get(tool["name"], bool(tool.get("read_only")))
        # Read-only tools run freely. A tool that can change data asks the user before EVERY call, unless they chose "always".
        approval = "none" if tool.get("read_only") else ("always" if approvals.get(tool["name"]) == "always" else "ask")
        result.append({**tool, "enabled": bool(enabled), "approval": approval})
    return result


def public_view(row: dict[str, Any]) -> dict[str, Any]:
    """What the browser may see. Never includes the token."""
    return {
        "id": row["id"], "name": row["name"], "server_url": row["server_url"], "auth_type": row["auth_type"],
        "token_hint": row.get("token_hint"), "enabled": row["enabled"], "last_tested_at": row.get("last_tested_at"),
        "last_error": row.get("last_error"), "needs_reauth": bool(row.get("needs_reauth")),
        "connected": bool(row.get("encrypted_oauth")) if row["auth_type"] == "oauth" else True,
        "has_resources": bool(row.get("has_resources")),
        "tools": [{"name": t["name"], "description": t.get("description", ""), "read_only": bool(t.get("read_only")),
                   "enabled": t["enabled"], "approval": t["approval"]} for t in effective_tools(row)],
    }


def _owned(owner_id: str, connector_id: str) -> dict[str, Any]:
    rows = _client().table(TABLE).select("*").eq("owner_id", owner_id).eq("id", connector_id).limit(1).execute().data or []
    if not rows:
        raise ConnectorError("Connector not found.")
    return rows[0]


def list_connectors(owner_id: str) -> list[dict[str, Any]]:
    rows = _client().table(TABLE).select("*").eq("owner_id", owner_id).order("created_at").execute().data or []
    return [public_view(r) for r in rows]


def create_connector(owner_id: str, name: str, server_url: str, token: str | None, *, auth_type: str | None = None,
                     oauth_client_id: str | None = None, oauth_client_secret: str | None = None) -> dict[str, Any]:
    name = " ".join((name or "").split())
    if not 1 <= len(name) <= 60:
        raise ConnectorError("Give the connector a name (up to 60 characters).")
    try:
        connector_guard.check_url(server_url)
    except connector_guard.UnsafeUrl as exc:
        raise ConnectorError(str(exc)) from exc
    from app.services import connector_directory   # local import keeps this module's imports light
    if not connector_directory.is_allowed(server_url):
        raise ConnectorError("This deployment only allows servers from the approved list.")
    existing = _client().table(TABLE).select("id,name").eq("owner_id", owner_id).execute().data or []
    if len(existing) >= max_connectors():
        raise ConnectorError(f"You can add up to {max_connectors()} connectors.")
    if any(r["name"].lower() == name.lower() for r in existing):
        raise ConnectorError("You already have a connector with that name.")
    token = (token or "").strip()
    kind = auth_type or ("bearer" if token else "none")
    if kind not in AUTH_TYPES:
        raise ConnectorError("Unknown sign-in type.")
    if kind == "oauth":
        token = ""
    row = {
        "owner_id": owner_id, "name": name, "server_url": server_url.strip(), "scope": "user",
        "auth_type": kind,
        "oauth_client_id": (oauth_client_id or "").strip() or None if kind == "oauth" else None,
        "encrypted_client_secret": encrypt_secret(oauth_client_secret.strip()) if kind == "oauth" and (oauth_client_secret or "").strip() else None,
        "encrypted_token": encrypt_secret(token) if token else None,
        "token_hint": ("…" + token[-4:]) if len(token) > 8 else ("••••" if token else None),
    }
    return public_view(_client().table(TABLE).insert(row).execute().data[0])


def update_connector(owner_id: str, connector_id: str, *, enabled: bool | None = None,
                     tool_overrides: dict[str, bool] | None = None, token: str | None = None) -> dict[str, Any]:
    row = _owned(owner_id, connector_id)
    changes: dict[str, Any] = {"updated_at": _now()}
    if enabled is not None:
        changes["enabled"] = bool(enabled)
    if tool_overrides is not None:
        known = {t["name"] for t in row.get("tools_cache") or []}
        new_overrides = {k: bool(v) for k, v in tool_overrides.items() if k in known}
        changes["tool_overrides"] = new_overrides
        old = row.get("tool_overrides") or {}
        approvals = dict(row.get("tool_approvals") or {})
        for name, value in new_overrides.items():          # turning a tool off or on again resets "always allow"
            if old.get(name) != value:
                approvals.pop(name, None)
        changes["tool_approvals"] = approvals
    if token is not None:
        token = token.strip()
        changes.update(auth_type="bearer" if token else "none", encrypted_token=encrypt_secret(token) if token else None,
                       token_hint=("…" + token[-4:]) if len(token) > 8 else ("••••" if token else None))
    updated = _client().table(TABLE).update(changes).eq("owner_id", owner_id).eq("id", connector_id).execute().data
    return public_view(updated[0] if updated else {**row, **changes})


def set_tool_always(owner_id: str, connector_id: str, tool: str) -> None:
    """The user chose "Always allow" for a write tool."""
    row = _owned(owner_id, connector_id)
    approvals = dict(row.get("tool_approvals") or {})
    approvals[tool] = "always"
    _client().table(TABLE).update({"tool_approvals": approvals, "updated_at": _now()}).eq("owner_id", owner_id).eq("id", connector_id).execute()


def delete_connector(owner_id: str, connector_id: str) -> None:
    _client().table(TABLE).delete().eq("owner_id", owner_id).eq("id", connector_id).execute()


def _token_of(row: dict[str, Any]) -> str | None:
    if row.get("auth_type") == "oauth":
        from app.services import connector_oauth   # local import: connector_oauth uses this module
        token = connector_oauth.token_for(row)
        if token is None:
            raise ConnectorError("Sign in to this connector first." if not row.get("encrypted_oauth")
                                 else "Sign in again to keep using this connector.")
        return token
    if not row.get("encrypted_token"):
        return None
    token = decrypt_secret(row["encrypted_token"])
    if token is None:
        raise ConnectorError("The stored token could not be read. Save the token again.")
    return token


def test_connector(owner_id: str, connector_id: str, client_factory=McpHttpClient) -> dict[str, Any]:
    """Connect, list the tools and remember them. A failure is stored as last_error and returned, not raised."""
    row = _owned(owner_id, connector_id)
    error: str | None = None
    tools: list[dict[str, Any]] = row.get("tools_cache") or []
    has_resources = bool(row.get("has_resources"))
    try:
        client = client_factory(row["server_url"], _token_of(row))
        tools = client.list_tools()
        has_resources = bool(getattr(client, "capabilities", {}).get("resources"))
    except connector_guard.UnsafeUrl as exc:
        error = str(exc)
    except McpError as exc:
        error = str(exc)
    except ConnectorError as exc:
        error = str(exc)
    changes = {"tools_cache": tools, "has_resources": has_resources, "last_tested_at": _now(), "last_error": error, "updated_at": _now()}
    updated = _client().table(TABLE).update(changes).eq("owner_id", owner_id).eq("id", connector_id).execute().data
    return public_view(updated[0] if updated else {**row, **changes})


def _store_audit(owner_id: str, connector_id: str, tool: str, arg_names: list[str], ok: bool, ms: int) -> None:
    """Durable audit trail of connector calls (argument NAMES only, never values or results)."""
    _client().table("mcp_audit").insert({"owner_id": owner_id, "connector_id": connector_id, "tool": tool[:128],
                                         "arg_names": arg_names[:20], "ok": ok, "duration_ms": ms}).execute()


def load_session(owner_id: str) -> ConnectorSession | None:
    """This user's enabled connectors with their enabled tools, or None. Problems are logged and mean 'no connectors'."""
    try:
        rows = _client().table(TABLE).select("*").eq("owner_id", owner_id).eq("enabled", True).execute().data or []
    except Exception:
        logger.warning("Could not load connectors; continuing without them", exc_info=True)
        return None
    connectors = []
    for row in rows:
        try:
            token = _token_of(row)
        except ConnectorError:
            logger.warning("Skipping connector %s: token unreadable", row.get("id"))
            continue
        tools = [t for t in effective_tools(row) if t["enabled"]]
        if tools or row.get("has_resources"):
            connectors.append({"id": row["id"], "name": row["name"], "url": row["server_url"], "token": token, "tools": tools,
                               "resources": bool(row.get("has_resources"))})
    session = ConnectorSession(owner_id, connectors)
    session.audit = _store_audit
    return session if session.has_tools else None
