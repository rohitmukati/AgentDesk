from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.main as api
import app.api.routes as api_routes
from app.services import connector_service as svc
from tests.test_connectors import FakeSupabase, db, fake_factory  # noqa: F401  (db fixture)


@pytest.fixture
def client(monkeypatch, db):
    import app.core.jwt as jwt_service
    secret = "test-only-signing-secret-at-least-32-bytes-long"
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", secret)
    monkeypatch.setattr(api_routes, "JWT_SECRET_KEY", secret)
    monkeypatch.setattr(api_routes, "SUPABASE_URL", "https://supabase.example.test")
    monkeypatch.setattr(api_routes, "SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    original = svc.test_connector
    monkeypatch.setattr(svc, "test_connector", lambda owner, cid, client_factory=None: original(owner, cid, client_factory=fake_factory([])))
    token = jwt_service.create_access_token({"id": str(uuid4()), "email": "c@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {token}"}) as c:
        yield c


def test_connector_lifecycle_over_http(client):
    created = client.post("/api/v1/settings/connectors", json={"name": "Notes", "server_url": "https://mcp.example.com/mcp", "token": "secret-token-1234"})
    assert created.status_code == 201
    body = created.json()
    assert body["auth_type"] == "bearer" and body["token_hint"] == "…1234" and "secret-token-1234" not in created.text
    assert {t["name"]: t["enabled"] for t in body["tools"]} == {"search_notes": True, "delete_note": False}
    cid = body["id"]
    assert client.get("/api/v1/settings/connectors").json()["connectors"][0]["id"] == cid
    patched = client.patch(f"/api/v1/settings/connectors/{cid}", json={"tool_overrides": {"delete_note": True}, "enabled": False})
    assert patched.status_code == 200 and patched.json()["enabled"] is False
    assert client.post(f"/api/v1/settings/connectors/{cid}/test").status_code == 200
    assert client.delete(f"/api/v1/settings/connectors/{cid}").json() == {"deleted": True}
    assert client.get("/api/v1/settings/connectors").json()["connectors"] == []


def test_validation_and_auth(client):
    assert client.post("/api/v1/settings/connectors", json={"name": "X", "server_url": "http://10.0.0.1/mcp"}).status_code == 422
    assert client.patch(f"/api/v1/settings/connectors/{uuid4()}", json={"enabled": True}).status_code == 404
    anonymous = TestClient(api.app)
    assert anonymous.get("/api/v1/settings/connectors").status_code in (401, 403)


def test_directory_route(client, monkeypatch, tmp_path):
    path = tmp_path / "d.json"
    path.write_text('[{"name": "Team notes", "server_url": "https://mcp.example.com/mcp", "auth_type": "oauth"}]')
    monkeypatch.setenv("MCP_DIRECTORY_FILE", str(path))
    body = client.get("/api/v1/connector-directory").json()
    assert body["entries"][0]["name"] == "Team notes" and body["directory_only"] is False
