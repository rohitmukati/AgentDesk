import asyncio
import contextvars
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.concurrency import run_in_threadpool

import app.api.routes as api_routes
import app.core.crypto as crypto
import app.main as api
import app.services.agent_service as agent_service
import app.services.api_key_service as key_service
from app.core.request_keys import ProviderKeys, current_keys, set_request_keys


# ── encryption ────────────────────────────────────────────────────────────────

def test_encryption_roundtrip_and_rotation(monkeypatch):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setattr(crypto.config, "API_KEY_ENCRYPTION_KEY", old)
    token = crypto.encrypt_secret("AIza-secret-123456")
    assert "AIza" not in token
    monkeypatch.setattr(crypto.config, "API_KEY_ENCRYPTION_KEY", f"{new},{old}")
    assert crypto.decrypt_secret(token) == "AIza-secret-123456"
    monkeypatch.setattr(crypto.config, "API_KEY_ENCRYPTION_KEY", new)
    assert crypto.decrypt_secret(token) is None  # old key removed -> unreadable, not a crash


def test_encryption_requires_configuration(monkeypatch):
    monkeypatch.setattr(crypto.config, "API_KEY_ENCRYPTION_KEY", None)
    with pytest.raises(crypto.EncryptionNotConfigured):
        crypto.encrypt_secret("x")


# ── key resolution policy ─────────────────────────────────────────────────────

def _server(monkeypatch, google="srv-g", groq="srv-q", tavily="srv-t"):
    monkeypatch.setattr("app.core.request_keys.config.GOOGLE_API_KEY", google)
    monkeypatch.setattr("app.core.request_keys.config.GROQ_API_KEY", groq)
    monkeypatch.setattr("app.core.request_keys.config.TAVILY_API_KEY", tavily)


def test_fallback_on_no_user_keys_uses_server_env(monkeypatch):
    monkeypatch.setattr(agent_service, "ALLOW_SERVER_KEY_FALLBACK", True)
    monkeypatch.setattr(agent_service.api_key_service, "load_user_keys", lambda owner: {})
    monkeypatch.setattr(agent_service, "GOOGLE_API_KEY", "g")
    monkeypatch.setattr(agent_service, "TAVILY_API_KEY", "t")
    assert agent_service.resolve_request_keys("u") is None


def test_user_keys_win_and_server_fills_gaps_when_fallback_on(monkeypatch):
    _server(monkeypatch)
    monkeypatch.setattr(agent_service, "ALLOW_SERVER_KEY_FALLBACK", True)
    monkeypatch.setattr(agent_service.api_key_service, "load_user_keys", lambda owner: {"google": "user-g"})
    keys = agent_service.resolve_request_keys("u")
    assert (keys.google, keys.tavily, keys.groq) == ("user-g", "srv-t", "srv-q")


def test_fallback_off_never_uses_server_keys(monkeypatch):
    _server(monkeypatch)
    monkeypatch.setattr(agent_service, "ALLOW_SERVER_KEY_FALLBACK", False)
    monkeypatch.setattr(agent_service.api_key_service, "load_user_keys", lambda owner: {"google": "user-g"})
    with pytest.raises(HTTPException) as exc:
        agent_service.resolve_request_keys("u")
    assert exc.value.status_code == 428 and "Tavily" in exc.value.detail

    monkeypatch.setattr(agent_service.api_key_service, "load_user_keys",
                        lambda owner: {"google": "user-g", "tavily": "user-t"})
    keys = agent_service.resolve_request_keys("u")
    assert (keys.google, keys.tavily, keys.groq) == ("user-g", "user-t", None)  # no server Groq either


def test_fallback_off_without_any_key_asks_user_for_keys(monkeypatch):
    monkeypatch.setattr(agent_service, "ALLOW_SERVER_KEY_FALLBACK", False)
    monkeypatch.setattr(agent_service.api_key_service, "load_user_keys", lambda owner: {})
    with pytest.raises(HTTPException) as exc:
        agent_service.resolve_request_keys("u")
    assert exc.value.status_code == 428


# ── per-request isolation ─────────────────────────────────────────────────────

def test_lazy_models_use_current_request_keys_across_threads(monkeypatch):
    import app.llm.gemini as gemini

    class FakeModel:
        def __init__(self, key): self.key = key
        def invoke(self, _): return self.key
        def with_structured_output(self, schema, **kw): return self

    monkeypatch.setattr(gemini, "_build_models", lambda g, q: (FakeModel(g), FakeModel(g)))
    structured = gemini.llm.with_structured_output(dict, method="json_schema")  # import-time style usage

    async def one(user_key):
        set_request_keys(ProviderKeys(google=user_key))
        await asyncio.sleep(0.01)
        direct = await run_in_threadpool(structured.invoke, [])
        with ThreadPoolExecutor(2) as pool:  # same pattern as depth._execute_queries
            via_pool = pool.submit(contextvars.copy_context().run, structured.invoke, []).result()
        return direct, via_pool

    async def main():
        return await asyncio.gather(*[asyncio.create_task(one(f"key-{i}")) for i in range(8)])

    for index, result in enumerate(asyncio.run(main())):
        assert result == (f"key-{index}", f"key-{index}")


def test_missing_key_raises_clear_error():
    import app.llm.gemini as gemini
    from app.core.request_keys import MissingApiKeyError

    set_request_keys(ProviderKeys(google=None))
    with pytest.raises(MissingApiKeyError):
        gemini.llm.invoke([])
    set_request_keys(None)


# ── settings endpoints ────────────────────────────────────────────────────────

class FakeKeyDb:
    def __init__(self): self.rows = {}


@pytest.fixture
def keys_client(monkeypatch):
    import app.core.jwt as jwt_service
    secret = "test-only-signing-secret-at-least-32-bytes-long"
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", secret)
    db = FakeKeyDb()

    def status(owner):
        return [{
            "provider": p, "label": key_service.PROVIDER_LABELS[p], "required": p in key_service.REQUIRED_PROVIDERS,
            "configured": (owner, p) in db.rows, "hint": "…" + db.rows[(owner, p)][-4:] if (owner, p) in db.rows else None,
            "updated_at": None,
        } for p in key_service.PROVIDERS]

    monkeypatch.setattr(key_service, "list_status", status)
    monkeypatch.setattr(key_service, "save_key", lambda o, p, k: db.rows.__setitem__((o, p), k))
    monkeypatch.setattr(key_service, "delete_key", lambda o, p: db.rows.pop((o, p), None))
    monkeypatch.setattr(key_service, "validate_key",
                        lambda p, k: (_ for _ in ()).throw(key_service.KeyRejected("bad")) if k.startswith("bad") else None)
    owner = str(uuid4())
    token = jwt_service.create_access_token({"id": owner, "email": "u@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {token}"}) as client:
        yield client, db, owner


def test_save_list_delete_never_exposes_the_key(keys_client):
    client, db, owner = keys_client
    r = client.put("/api/v1/settings/api-keys/google", json={"api_key": "AIzaSyDUMMYKEY1234"})
    assert r.status_code == 200
    assert "AIzaSyDUMMYKEY1234" not in r.text
    google = next(p for p in r.json()["providers"] if p["provider"] == "google")
    assert google["configured"] and google["hint"] == "…1234"
    assert "AIzaSyDUMMYKEY1234" not in client.get("/api/v1/settings/api-keys").text
    r = client.delete("/api/v1/settings/api-keys/google")
    assert next(p for p in r.json()["providers"] if p["provider"] == "google")["configured"] is False


def test_rejected_unknown_and_malformed_keys(keys_client):
    client, _, _ = keys_client
    assert client.put("/api/v1/settings/api-keys/google", json={"api_key": "bad-key-12345"}).status_code == 422
    assert client.put("/api/v1/settings/api-keys/openai", json={"api_key": "sk-12345678"}).status_code == 404
    assert client.put("/api/v1/settings/api-keys/google", json={"api_key": "has space 1234"}).status_code == 422
    assert client.put("/api/v1/settings/api-keys/google", json={"api_key": "short"}).status_code == 422


def test_settings_require_login():
    assert TestClient(api.app).get("/api/v1/settings/api-keys").status_code == 401
