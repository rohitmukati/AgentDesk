"""OAuth 2.1 client for MCP servers (MCP authorization spec 2025-11-25)."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.services import safe_http
from app.services.connector_guard import UnsafeUrl

Http = Callable[..., Any]


class OAuthError(RuntimeError):
    """A problem during the OAuth flow. The message is safe to show to the user."""


@dataclass
class Discovery:
    resource: str                      # canonical MCP server URI (RFC 8707)
    authorization_server: str
    metadata: dict[str, Any]           # authorization server metadata
    scope: str | None = None           # scope from the challenge, else all scopes_supported, else None
    prm: dict[str, Any] = field(default_factory=dict)


@dataclass
class ClientInfo:
    client_id: str
    client_secret: str | None = None
    method: str = "none"               # preregistered | cimd | dcr


def canonical_resource(url: str) -> str:
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def parse_www_authenticate(header: str) -> dict[str, str]:
    """Parameters of a `Bearer` challenge, e.g. resource_metadata, scope, error."""
    if not header:
        return {}
    return {k.lower(): v for k, v in re.findall(r'([A-Za-z_]+)="([^"]*)"', header)}


def _get_json(url: str, http: Http) -> dict[str, Any] | None:
    try:
        response = http("GET", url, headers={"Accept": "application/json"})
    except (safe_http.SafeHttpError, UnsafeUrl):
        return None
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _https(url: Any, what: str) -> str:
    """Only https URLs are accepted from servers (http only for loopback during development, via the guard)."""
    text = str(url or "")
    scheme = urlsplit(text).scheme
    if scheme not in {"https", "http"} or not urlsplit(text).netloc:
        raise OAuthError(f"The server returned an invalid {what}.")
    return text


def _prm_candidates(server_url: str) -> list[str]:
    parts = urlsplit(server_url)
    root = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/")
    urls = [f"{root}/.well-known/oauth-protected-resource{path}"] if path else []
    urls.append(f"{root}/.well-known/oauth-protected-resource")
    return urls


def _as_candidates(issuer: str) -> list[str]:
    parts = urlsplit(issuer)
    root = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/")
    if path:
        return [f"{root}/.well-known/oauth-authorization-server{path}",
                f"{root}/.well-known/openid-configuration{path}",
                f"{root}{path}/.well-known/openid-configuration"]
    return [f"{root}/.well-known/oauth-authorization-server", f"{root}/.well-known/openid-configuration"]


def discover(server_url: str, www_authenticate: str, http: Http) -> Discovery:
    """Find the authorization server for an MCP server that answered 401."""
    challenge = parse_www_authenticate(www_authenticate)
    prm = None
    urls = ([challenge["resource_metadata"]] if challenge.get("resource_metadata") else []) + _prm_candidates(server_url)
    for url in urls:
        try:
            prm = _get_json(_https(url, "metadata address"), http)
        except OAuthError:
            prm = None
        if prm and prm.get("authorization_servers"):
            break
        prm = None
    if not prm:
        raise OAuthError("This server does not describe how to sign in (no protected resource metadata).")
    servers = prm.get("authorization_servers") or []
    issuer = _https(servers[0] if isinstance(servers, list) and servers else "", "authorization server address")
    metadata = None
    for url in _as_candidates(issuer):
        metadata = _get_json(url, http)
        if metadata and metadata.get("authorization_endpoint") and metadata.get("token_endpoint"):
            break
        metadata = None
    if not metadata:
        raise OAuthError("Could not read the sign-in server's metadata.")
    for key in ("authorization_endpoint", "token_endpoint"):
        _https(metadata.get(key), key.replace("_", " "))
    if "S256" not in (metadata.get("code_challenge_methods_supported") or []):
        raise OAuthError("The sign-in server does not support PKCE (S256), so it cannot be used safely.")
    scope = challenge.get("scope") or None
    if scope is None and isinstance(prm.get("scopes_supported"), list) and prm["scopes_supported"]:
        scope = " ".join(str(s) for s in prm["scopes_supported"])
    return Discovery(canonical_resource(server_url), issuer, metadata, scope, prm)


def register_client(
    discovery: Discovery, redirect_uri: str, http: Http, *,
    preregistered: ClientInfo | None = None, client_metadata_url: str | None = None, client_name: str = "Research Agent",
) -> ClientInfo:
    """Priority from the spec: pre-registered, then Client ID Metadata Document, then Dynamic Client Registration."""
    if preregistered and preregistered.client_id:
        return ClientInfo(preregistered.client_id, preregistered.client_secret, "preregistered")
    meta = discovery.metadata
    if meta.get("client_id_metadata_document_supported") is True and client_metadata_url \
            and urlsplit(client_metadata_url).scheme == "https" and urlsplit(client_metadata_url).path not in ("", "/"):
        return ClientInfo(client_metadata_url, None, "cimd")
    endpoint = meta.get("registration_endpoint")
    if endpoint:
        body = {"client_name": client_name, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none"}
        try:
            response = http("POST", _https(endpoint, "registration address"), headers={"Content-Type": "application/json",
                            "Accept": "application/json"}, content=json.dumps(body))
        except (safe_http.SafeHttpError, UnsafeUrl) as exc:
            raise OAuthError("Could not register with the sign-in server.") from exc
        if response.status_code in (200, 201):
            try:
                data = response.json()
            except ValueError:
                data = {}
            if isinstance(data, dict) and data.get("client_id"):
                return ClientInfo(str(data["client_id"]), data.get("client_secret"), "dcr")
        raise OAuthError("The sign-in server refused to register this app.")
    raise OAuthError("The sign-in server needs a pre-registered app. Enter a client ID for this connector.")


def new_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorization_url(discovery: Discovery, client: ClientInfo, redirect_uri: str, state: str, challenge: str) -> str:
    base = discovery.metadata["authorization_endpoint"]
    parts = urlsplit(base)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query += [("response_type", "code"), ("client_id", client.client_id), ("redirect_uri", redirect_uri), ("state", state),
              ("code_challenge", challenge), ("code_challenge_method", "S256"), ("resource", discovery.resource)]
    if discovery.scope:
        query.append(("scope", discovery.scope))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _token_request(token_endpoint: str, form: dict[str, str], client: ClientInfo, http: Http) -> dict[str, Any]:
    form = dict(form)
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    if client.client_secret:
        basic = base64.b64encode(f"{client.client_id}:{client.client_secret}".encode()).decode()
        headers["Authorization"] = f"Basic {basic}"
    else:
        form["client_id"] = client.client_id
    try:
        response = http("POST", token_endpoint, headers=headers, content=urlencode(form))
    except (safe_http.SafeHttpError, UnsafeUrl) as exc:
        raise OAuthError("Could not reach the sign-in server.") from exc
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code != 200 or not isinstance(data, dict) or not data.get("access_token"):
        error = str(data.get("error", "")) if isinstance(data, dict) else ""
        raise OAuthError("The sign-in server did not accept the request" + (f" ({error[:60]})." if error else "."))
    return data


def _normalise_tokens(data: dict[str, Any], previous_refresh: str | None = None) -> dict[str, Any]:
    expires_in = data.get("expires_in")
    try:
        expires_at = time.time() + float(expires_in) if expires_in is not None else None
    except (TypeError, ValueError):
        expires_at = None
    return {"access_token": str(data["access_token"]), "refresh_token": data.get("refresh_token") or previous_refresh,
            "expires_at": expires_at, "scope": data.get("scope")}


def exchange_code(token_endpoint: str, client: ClientInfo, code: str, verifier: str, redirect_uri: str, resource: str,
                  http: Http) -> dict[str, Any]:
    data = _token_request(token_endpoint, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                                           "code_verifier": verifier, "resource": resource}, client, http)
    return _normalise_tokens(data)


def refresh_tokens(token_endpoint: str, client: ClientInfo, refresh_token: str, resource: str, http: Http) -> dict[str, Any]:
    data = _token_request(token_endpoint, {"grant_type": "refresh_token", "refresh_token": refresh_token, "resource": resource},
                          client, http)
    return _normalise_tokens(data, previous_refresh=refresh_token)   # rotation: a new refresh token replaces the old one


def is_expired(tokens: dict[str, Any], skew: float = 60.0) -> bool:
    expires_at = tokens.get("expires_at")
    return bool(expires_at) and time.time() >= float(expires_at) - skew
