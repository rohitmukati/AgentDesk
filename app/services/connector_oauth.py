"""OAuth sign-in for a user's MCP connector: start (discovery + registration + PKCE), callback, and token refresh."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from app.core.crypto import decrypt_secret, encrypt_secret
from app.services import connector_service as svc
from app.services import mcp_oauth as oauth
from app.services import safe_http
from app.services.mcp_client import McpAuthRequired, McpError, McpHttpClient

logger = logging.getLogger("research_agent.connectors")
STATES = "mcp_oauth_states"
STATE_TTL = timedelta(minutes=10)
CALLBACK_PATH = "/api/v1/oauth/mcp/callback"
CLIENT_METADATA_PATH = "/api/v1/oauth/mcp/client-metadata.json"


def public_base_url() -> str:
    return os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").strip().rstrip("/")


def redirect_uri() -> str:
    return public_base_url() + CALLBACK_PATH


def client_metadata_url() -> str | None:
    """A Client ID Metadata Document needs a public https URL, so it is only offered when the app is served over https."""
    base = public_base_url()
    return base + CLIENT_METADATA_PATH if base.startswith("https://") else None


def client_metadata_document() -> dict[str, Any]:
    return {
        "client_id": client_metadata_url() or "", "client_name": "Research Agent", "client_uri": public_base_url(),
        "redirect_uris": [redirect_uri()], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none",
    }


def _http(method: str, url: str, **kw):
    return safe_http.request(method, url, **kw)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def start(owner_id: str, connector_id: str, http=_http) -> str:
    row = svc._owned(owner_id, connector_id)
    if row["auth_type"] != "oauth":
        raise svc.ConnectorError("This connector does not use OAuth sign-in.")
    # Probe without a token: a protected server answers 401 and tells us where its metadata is.
    challenge = ""
    try:
        McpHttpClient(row["server_url"], None).initialize()
        raise svc.ConnectorError("This server did not ask for sign-in. Use 'No token' for it.")
    except McpAuthRequired as exc:
        challenge = exc.www_authenticate
    except McpError as exc:
        raise svc.ConnectorError(str(exc)) from exc
    try:
        found = oauth.discover(row["server_url"], challenge, http)
        pre = None
        if row.get("oauth_client_id"):
            secret = decrypt_secret(row["encrypted_client_secret"]) if row.get("encrypted_client_secret") else None
            pre = oauth.ClientInfo(row["oauth_client_id"], secret)
        client = oauth.register_client(found, redirect_uri(), http, preregistered=pre, client_metadata_url=client_metadata_url())
    except oauth.OAuthError as exc:
        raise svc.ConnectorError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - guard errors etc. become a clean message
        raise svc.ConnectorError(str(exc) if isinstance(exc, ValueError) else "Could not start the sign-in.") from exc
    verifier, challenge_code = oauth.new_pkce()
    state = secrets.token_urlsafe(32)
    payload = {"verifier": verifier, "client": {"id": client.client_id, "secret": client.client_secret, "method": client.method},
               "token_endpoint": found.metadata["token_endpoint"], "resource": found.resource, "scope": found.scope,
               "redirect_uri": redirect_uri()}
    svc._client().table(STATES).delete().eq("connector_id", connector_id).execute()   # one pending sign-in per connector
    svc._client().table(STATES).insert({
        "state_hash": _hash(state), "owner_id": owner_id, "connector_id": connector_id,
        "encrypted_payload": encrypt_secret(json.dumps(payload)), "expires_at": (_now() + STATE_TTL).isoformat(),
    }).execute()
    return oauth.build_authorization_url(found, client, redirect_uri(), state, challenge_code)


def handle_callback(state: str, code: str, http=_http) -> str:
    """Finish the sign-in. `state` is secret, random and single use, and ties the callback to the user who started it."""
    rows = svc._client().table(STATES).select("*").eq("state_hash", _hash(state or "")).limit(1).execute().data or []
    if not rows:
        raise svc.ConnectorError("This sign-in link is invalid or was already used.")
    row = rows[0]
    svc._client().table(STATES).delete().eq("state_hash", row["state_hash"]).execute()   # single use, even on failure
    expires = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
    if expires < _now():
        raise svc.ConnectorError("The sign-in took too long. Please try again.")
    if not code:
        raise svc.ConnectorError("The sign-in did not return a code.")
    raw = decrypt_secret(row["encrypted_payload"])
    if raw is None:
        raise svc.ConnectorError("The sign-in could not be verified.")
    payload = json.loads(raw)
    client = oauth.ClientInfo(payload["client"]["id"], payload["client"].get("secret"), payload["client"].get("method", "none"))
    try:
        tokens = oauth.exchange_code(payload["token_endpoint"], client, code, payload["verifier"], payload["redirect_uri"],
                                     payload["resource"], http)
    except oauth.OAuthError as exc:
        raise svc.ConnectorError(str(exc)) from exc
    blob = {**tokens, "token_endpoint": payload["token_endpoint"], "resource": payload["resource"],
            "client_id": client.client_id, "client_secret": client.client_secret, "method": client.method}
    svc._client().table(svc.TABLE).update({
        "encrypted_oauth": encrypt_secret(json.dumps(blob)), "needs_reauth": False, "last_error": None,
        "updated_at": _now().isoformat(),
    }).eq("owner_id", row["owner_id"]).eq("id", row["connector_id"]).execute()
    return row["connector_id"]


def token_for(row: dict[str, Any], http=_http) -> str | None:
    """A usable access token for an OAuth connector (refreshing it when it is about to expire), or None."""
    if not row.get("encrypted_oauth"):
        return None
    raw = decrypt_secret(row["encrypted_oauth"])
    if raw is None:
        return None
    blob = json.loads(raw)
    if not oauth.is_expired(blob):
        return blob["access_token"]
    if not blob.get("refresh_token"):
        _mark_reauth(row)
        return None
    client = oauth.ClientInfo(blob["client_id"], blob.get("client_secret"), blob.get("method", "none"))
    try:
        fresh = oauth.refresh_tokens(blob["token_endpoint"], client, blob["refresh_token"], blob["resource"], http)
    except oauth.OAuthError:
        _mark_reauth(row)
        return None
    blob.update(fresh)
    svc._client().table(svc.TABLE).update({"encrypted_oauth": encrypt_secret(json.dumps(blob)), "updated_at": _now().isoformat()}) \
        .eq("owner_id", row["owner_id"]).eq("id", row["id"]).execute()
    return blob["access_token"]


def _mark_reauth(row: dict[str, Any]) -> None:
    logger.info("connector %s needs sign-in again", row.get("id"))
    svc._client().table(svc.TABLE).update({"needs_reauth": True, "last_error": "Sign in again to keep using this connector."}) \
        .eq("owner_id", row["owner_id"]).eq("id", row["id"]).execute()
