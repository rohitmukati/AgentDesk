"""Workspace HTTP routes: list / preview / download / delete, isolation between users, and cleanup on chat delete."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.api.routes as api_routes
import app.main as api
import app.services.agent_service as agent_service
from app.services.workspace import Workspace
from tests.fake_store import InMemoryChatStore


@pytest.fixture
def env(monkeypatch, tmp_path):
    import app.core.jwt as jwt_service
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", "test-only-signing-secret-at-least-32-bytes-long")
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: store)

    def client_for(owner):
        token = jwt_service.create_access_token({"id": owner, "email": "u@example.com"})
        return TestClient(api.app, headers={"Authorization": f"Bearer {token}"})

    owner = str(uuid4())
    cid = store.ensure_conversation(owner, None)
    return client_for, owner, cid, store, tmp_path


def put(owner, cid, path, content, root):
    Workspace(owner, cid, root=root).write_text(path, content) if isinstance(content, str) else \
        Workspace(owner, cid, root=root).write_bytes(path, content)


def test_list_preview_download_delete(env):
    client_for, owner, cid, _, root = env
    client = client_for(owner)
    base = f"/api/v1/conversations/{cid}/workspace"
    assert client.get(base).json() == []
    put(owner, cid, "site/index.html", "<h1>Hi</h1>", root)

    files = client.get(base).json()
    assert [f["path"] for f in files] == ["site/index.html"] and files[0]["size"] == 11

    preview = client.get(f"{base}/content", params={"path": "site/index.html"}).json()
    assert preview == {"path": "site/index.html", "size": 11, "is_text": True, "content": "<h1>Hi</h1>", "truncated": False}

    dl = client.get(f"{base}/download", params={"path": "site/index.html"})
    assert dl.status_code == 200 and dl.content == b"<h1>Hi</h1>"
    assert dl.headers["content-disposition"] == 'attachment; filename="index.html"'
    assert dl.headers["x-content-type-options"] == "nosniff" and dl.headers["cache-control"] == "no-store"

    assert client.delete(base, params={"path": "site/index.html"}).json() == {"deleted": True}
    assert client.get(base).json() == []
    assert client.get(f"{base}/download", params={"path": "site/index.html"}).status_code == 404
    assert client.delete(base, params={"path": "site/index.html"}).status_code == 404


def test_binary_file_has_no_preview_but_downloads(env):
    client_for, owner, cid, _, root = env
    client = client_for(owner)
    put(owner, cid, "logo.png", b"\x89PNG\x00\x01\x02", root)
    base = f"/api/v1/conversations/{cid}/workspace"
    body = client.get(f"{base}/content", params={"path": "logo.png"}).json()
    assert body["is_text"] is False and body["content"] == ""
    assert client.get(f"{base}/download", params={"path": "logo.png"}).content == b"\x89PNG\x00\x01\x02"


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", ".env", "a/../../x"])
def test_unsafe_paths_are_400(env, path):
    client_for, owner, cid, _, _ = env
    client = client_for(owner)
    base = f"/api/v1/conversations/{cid}/workspace"
    for suffix in ("/content", "/download"):
        assert client.get(base + suffix, params={"path": path}).status_code == 400
    assert client.delete(base, params={"path": path}).status_code == 400


def test_other_users_cannot_reach_a_workspace(env):
    client_for, owner, cid, store, root = env
    put(owner, cid, "secret.txt", "mine", root)
    intruder = client_for(str(uuid4()))
    base = f"/api/v1/conversations/{cid}/workspace"
    assert intruder.get(base).status_code == 404
    assert intruder.get(f"{base}/content", params={"path": "secret.txt"}).status_code == 404
    assert intruder.get(f"{base}/download", params={"path": "secret.txt"}).status_code == 404
    assert intruder.delete(base, params={"path": "secret.txt"}).status_code == 404
    assert Workspace(owner, cid, root=root).exists("secret.txt")          # untouched


def test_requests_without_a_token_are_refused(env):
    _, _, cid, _, _ = env
    anonymous = TestClient(api.app)
    assert anonymous.get(f"/api/v1/conversations/{cid}/workspace").status_code in (401, 403)


def test_deleting_the_chat_removes_its_files(env):
    client_for, owner, cid, _, root = env
    client = client_for(owner)
    put(owner, cid, "a.txt", "x", root)
    other = str(uuid4())
    put(owner, other, "keep.txt", "y", root)                                # another chat id: must survive
    assert client.delete(f"/api/v1/conversations/{cid}").status_code == 200
    assert Workspace(owner, cid, root=root).list() == []
    assert Workspace(owner, other, root=root).exists("keep.txt")


def test_a_cleanup_failure_does_not_fail_the_delete(env, monkeypatch):
    client_for, owner, cid, _, _ = env
    monkeypatch.setattr(api_routes, "get_workspace", lambda *a: (_ for _ in ()).throw(RuntimeError("disk gone")))
    assert client_for(owner).delete(f"/api/v1/conversations/{cid}").status_code == 200
