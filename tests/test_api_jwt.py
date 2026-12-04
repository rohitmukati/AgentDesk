from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

import app.api.routes as api_routes
import app.main as api
import app.core.jwt as jwt_service
from tests.fake_store import InMemoryChatStore

TEST_SECRET = "test-only-signing-secret-at-least-32-bytes-long"
TEST_USER_ID = str(uuid4())


@pytest.fixture
def jwt_client(monkeypatch):
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", TEST_SECRET)
    monkeypatch.setattr(api_routes, "JWT_SECRET_KEY", TEST_SECRET)
    monkeypatch.setattr(api_routes, "SUPABASE_URL", "https://supabase.example.test")
    monkeypatch.setattr(api_routes, "SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    token = jwt_service.create_access_token({"id": TEST_USER_ID, "email": "test@example.com"})
    return TestClient(api.app, headers={"Authorization": f"Bearer {token}"})


def test_protected_conversations_require_bearer_token(monkeypatch):
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", TEST_SECRET)
    with TestClient(api.app) as unauthenticated_client:
        response = unauthenticated_client.get("/api/v1/conversations")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_invalid_token_is_rejected(monkeypatch):
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", TEST_SECRET)
    with TestClient(api.app, headers={"Authorization": "Bearer not.a.valid-token"}) as client:
        response = client.get("/api/v1/conversations")
    assert response.status_code == 401


def test_expired_token_is_rejected(monkeypatch):
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", TEST_SECRET)
    now = datetime.now(timezone.utc)
    expired_token = jwt.encode(
        {
            "sub": TEST_USER_ID,
            "email": "test@example.com",
            "token_type": "access",
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
            "iss": jwt_service.JWT_ISSUER,
            "aud": jwt_service.JWT_AUDIENCE,
        },
        TEST_SECRET,
        algorithm="HS256",
    )
    with TestClient(api.app, headers={"Authorization": f"Bearer {expired_token}"}) as client:
        response = client.get("/api/v1/conversations")
    assert response.status_code == 401


def test_login_returns_access_token_and_user(monkeypatch):
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", TEST_SECRET)
    user = {"id": TEST_USER_ID, "email": "test@example.com"}
    monkeypatch.setattr(api_routes, "authenticate_user", lambda email, password: user)
    monkeypatch.setattr(api_routes, "create_refresh_session", lambda user_id, token_hash, expires_at: None)
    with TestClient(api.app) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "test@example.com", "password": "a-strong-password"},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["token_type"] == "bearer"
    assert payload["expires_in"] > 0
    cookie = response.headers.get("set-cookie", "")
    assert "research_agent_refresh=" in cookie
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()
    assert "no-store" in response.headers.get("cache-control", "")
    assert payload["user"]["id"] == TEST_USER_ID
    decoded = jwt_service.decode_access_token(payload["access_token"])
    assert decoded["sub"] == TEST_USER_ID


def test_refresh_rotates_cookie_and_returns_access_token(monkeypatch):
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", TEST_SECRET)
    monkeypatch.setattr(api_routes, "JWT_SECRET_KEY", TEST_SECRET)
    user = {"id": TEST_USER_ID, "email": "test@example.com"}
    seen = {}

    def fake_rotate(old_hash, new_hash, expires_at):
        seen["old_hash"] = old_hash
        seen["new_hash"] = new_hash
        seen["expires_at"] = expires_at
        return user

    monkeypatch.setattr(api_routes, "rotate_refresh_session", fake_rotate)
    with TestClient(api.app) as client:
        client.cookies.set("research_agent_refresh", "opaque-old-refresh-token", path="/api/v1/auth")
        response = client.post("/api/v1/auth/refresh")
    assert response.status_code == 200
    payload = response.json()
    assert payload["user"]["email"] == user["email"]
    assert jwt_service.decode_access_token(payload["access_token"])["sub"] == TEST_USER_ID
    assert seen["old_hash"] != "opaque-old-refresh-token"
    assert len(seen["old_hash"]) == 64
    assert len(seen["new_hash"]) == 64
    assert "research_agent_refresh=" in response.headers.get("set-cookie", "")


def test_refresh_without_cookie_requests_sign_in_again():
    with TestClient(api.app) as client:
        response = client.post("/api/v1/auth/refresh")
    assert response.status_code == 401
    assert "sign in again" in response.json()["detail"].lower()


def test_logout_revokes_cookie_session_and_clears_cookie(monkeypatch):
    seen = {}
    monkeypatch.setattr(api_routes, "revoke_refresh_session", lambda token_hash: seen.setdefault("hash", token_hash))
    with TestClient(api.app) as client:
        client.cookies.set("research_agent_refresh", "opaque-refresh-token", path="/api/v1/auth")
        response = client.post("/api/v1/auth/logout")
    assert response.status_code == 200
    assert len(seen["hash"]) == 64
    assert "max-age=0" in response.headers.get("set-cookie", "").lower()


def test_login_rejects_invalid_credentials(monkeypatch):
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", TEST_SECRET)
    monkeypatch.setattr(api_routes, "authenticate_user", lambda email, password: None)
    with TestClient(api.app) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "test@example.com", "password": "wrong-password"},
        )
    assert response.status_code == 401


def test_authorization_uses_token_subject_as_conversation_owner(monkeypatch, jwt_client):
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    created = jwt_client.post("/api/v1/conversations")
    assert created.status_code == 201
    conversation_id = created.json()["conversation_id"]

    another_user_token = jwt_service.create_access_token(
        {"id": str(uuid4()), "email": "other@example.com"}
    )
    with TestClient(api.app, headers={"Authorization": f"Bearer {another_user_token}"}) as another_client:
        response = another_client.get(f"/api/v1/conversations/{conversation_id}")
    assert response.status_code == 404
