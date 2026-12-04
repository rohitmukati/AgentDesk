import json
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

import app.api.routes as api_routes
import app.main as api
from app.services import connector_oauth as co, connector_service as svc
from app.services.mcp_client import McpAuthRequired
from tests.test_connectors import FakeSupabase, db  # noqa: F401
from tests.test_mcp_oauth import AS_META, PRM, scripted

PROBE = 'Bearer resource_metadata="https://mcp.example.com/prm", scope="files:read"'


@pytest.fixture()
def flow(db, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")

    class Probe:
        def __init__(self, url, token): pass
        def initialize(self): raise McpAuthRequired("rejected", 401, PROBE)
    monkeypatch.setattr(co, "McpHttpClient", Probe)
    http = scripted({
        ("GET", "https://mcp.example.com/prm"): PRM,
        ("GET", "https://auth.example.com/.well-known/oauth-authorization-server"): AS_META,
        ("POST", "https://auth.example.com/register"): lambda kw: httpx.Response(201, json={"client_id": "dyn-1"}),
        ("POST", "https://auth.example.com/token"): lambda kw: httpx.Response(200, json={
            "access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600}),
    })
    created = svc.create_connector("u1", "Notion", "https://mcp.example.com/mcp", None, auth_type="oauth")
    return db, http, created


def test_start_builds_a_pkce_url_and_stores_only_a_hashed_state(flow):
    db, http, created = flow
    url = co.start("u1", created["id"], http=http)
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert q["client_id"] == "dyn-1" and q["code_challenge_method"] == "S256" and q["scope"] == "files:read"
    assert q["redirect_uri"] == "http://localhost:8000/api/v1/oauth/mcp/callback" and q["resource"] == "https://mcp.example.com/mcp"
    row = db.tables[co.STATES][0]
    assert q["state"] not in json.dumps(row) and row["owner_id"] == "u1"


def test_full_sign_in_stores_encrypted_tokens_and_the_state_is_single_use(flow):
    db, http, created = flow
    state = parse_qs(urlsplit(co.start("u1", created["id"], http=http)).query)["state"][0]
    assert co.handle_callback(state, "CODE", http=http) == created["id"]
    row = next(r for r in db.rows if r.get("id") == created["id"])
    assert "AT1" not in json.dumps(row) and row["encrypted_oauth"]
    assert co.token_for(row, http=http) == "AT1"
    with pytest.raises(svc.ConnectorError, match="invalid or was already used"):
        co.handle_callback(state, "CODE", http=http)
    assert svc.public_view(row)["connected"] is True


def test_expired_state_and_unknown_state_are_rejected(flow):
    db, http, created = flow
    state = parse_qs(urlsplit(co.start("u1", created["id"], http=http)).query)["state"][0]
    db.tables[co.STATES][0]["expires_at"] = "2000-01-01T00:00:00+00:00"
    with pytest.raises(svc.ConnectorError, match="too long"):
        co.handle_callback(state, "CODE", http=http)
    with pytest.raises(svc.ConnectorError, match="invalid"):
        co.handle_callback("nope", "CODE", http=http)


def test_token_is_refreshed_when_expired_and_reauth_is_flagged_on_failure(flow):
    db, http, created = flow
    state = parse_qs(urlsplit(co.start("u1", created["id"], http=http)).query)["state"][0]
    co.handle_callback(state, "CODE", http=http)
    row = next(r for r in db.rows if r.get("id") == created["id"])
    from app.core.crypto import decrypt_secret, encrypt_secret
    blob = json.loads(decrypt_secret(row["encrypted_oauth"])); blob["expires_at"] = time.time() - 10
    row["encrypted_oauth"] = encrypt_secret(json.dumps(blob))
    refresh = scripted({("POST", "https://auth.example.com/token"): lambda kw: httpx.Response(200, json={"access_token": "AT2", "refresh_token": "RT2", "expires_in": 60})})
    assert co.token_for(row, http=refresh) == "AT2"
    assert json.loads(decrypt_secret(row["encrypted_oauth"]))["refresh_token"] == "RT2"
    blob["expires_at"] = time.time() - 10; blob["refresh_token"] = "RT2"
    row["encrypted_oauth"] = encrypt_secret(json.dumps(blob))
    bad = scripted({("POST", "https://auth.example.com/token"): lambda kw: httpx.Response(400, json={"error": "invalid_grant"})})
    assert co.token_for(row, http=bad) is None and row["needs_reauth"] is True


def test_session_skips_oauth_connectors_that_are_not_signed_in(flow):
    _, _, created = flow
    assert svc.load_session("u1") is None
    assert svc.test_connector("u1", created["id"])["last_error"] == "Sign in to this connector first."


def test_oauth_requires_a_server_that_asks_for_it(flow, monkeypatch):
    _, http, created = flow

    class Open:
        def __init__(self, *a): pass
        def initialize(self): return {}
    monkeypatch.setattr(co, "McpHttpClient", Open)
    with pytest.raises(svc.ConnectorError, match="did not ask for sign-in"):
        co.start("u1", created["id"], http=http)


def test_routes_start_and_callback(monkeypatch, flow):
    import app.core.jwt as jwt_service
    secret = "test-only-signing-secret-at-least-32-bytes-long"
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", secret)
    monkeypatch.setattr(api_routes, "JWT_SECRET_KEY", secret)
    monkeypatch.setattr(api_routes, "SUPABASE_URL", "https://supabase.example.test")
    monkeypatch.setattr(api_routes, "SUPABASE_SERVICE_ROLE_KEY", "k")
    uid = str(uuid4())
    token = jwt_service.create_access_token({"id": uid, "email": "o@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {token}"}) as client:
        made = client.post("/api/v1/settings/connectors", json={"name": "N2", "server_url": "https://mcp.example.com/mcp", "auth_type": "oauth"})
        assert made.status_code == 201 and made.json()["auth_type"] == "oauth" and made.json()["connected"] is False
        monkeypatch.setattr(co, "start", lambda owner, cid, http=None: "https://auth.example.com/authorize?x=1")
        assert client.post(f"/api/v1/settings/connectors/{made.json()['id']}/oauth/start").json()["authorization_url"].startswith("https://auth.example.com")
        anon = TestClient(api.app, follow_redirects=False)
        bad = anon.get("/api/v1/oauth/mcp/callback?state=nope&code=abc")
        assert bad.status_code == 303 and "connector=error" in bad.headers["location"]
        cancelled = anon.get("/api/v1/oauth/mcp/callback?error=access_denied")
        assert "cancelled" in cancelled.headers["location"]
        assert anon.get("/api/v1/oauth/mcp/client-metadata.json").json()["redirect_uris"][0].endswith("/api/v1/oauth/mcp/callback")
