"""Projects, step 1: the store (against a tiny fake Supabase client), the HTTP routes, isolation between users, files."""
import base64
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.api.project_routes as project_routes
import app.api.routes as api_routes
import app.main as api
import app.services.agent_service as agent_service
from app.services import projects as project_service
from app.services.chat_memory import ConversationNotFoundError
from app.services.projects import ProjectError, ProjectNotFoundError, ProjectStore
from app.services.workspace import Workspace
from tests.fake_project_store import InMemoryProjectStore
from tests.fake_store import InMemoryChatStore


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


@pytest.fixture
def env(monkeypatch, tmp_path):
    import app.core.jwt as jwt_service
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", "test-only-signing-secret-at-least-32-bytes-long")
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    chats = InMemoryChatStore()
    projects = InMemoryProjectStore(chats)
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: chats)
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: chats)
    monkeypatch.setattr(project_routes, "get_project_store", lambda: projects)

    def client_for(owner):
        token = jwt_service.create_access_token({"id": owner, "email": "u@example.com"})
        return TestClient(api.app, headers={"Authorization": f"Bearer {token}"})

    return SimpleNamespace(client_for=client_for, chats=chats, projects=projects, root=tmp_path,
                           alice=str(uuid4()), bob=str(uuid4()))


# ── routes: projects ────────────────────────────────────────────────────────────────────────────────────────────
def test_routes_need_a_signed_in_user():
    client = TestClient(api.app)
    assert client.get("/api/v1/projects").status_code == 401
    assert client.post("/api/v1/projects", json={"name": "x"}).status_code == 401


def test_create_list_get_update_delete(env):
    c = env.client_for(env.alice)
    made = c.post("/api/v1/projects", json={"name": "  Thesis  ", "instructions": "Answer in Hinglish."})
    assert made.status_code == 201
    project = made.json()
    assert project["name"] == "Thesis" and project["instructions"] == "Answer in Hinglish."
    pid = project["project_id"]
    assert [p["project_id"] for p in c.get("/api/v1/projects").json()] == [pid]
    assert c.get(f"/api/v1/projects/{pid}").json()["name"] == "Thesis"
    changed = c.patch(f"/api/v1/projects/{pid}", json={"instructions": "Be brief."}).json()
    assert changed["instructions"] == "Be brief." and changed["name"] == "Thesis"
    assert c.patch(f"/api/v1/projects/{pid}", json={"name": "Thesis 2"}).json()["instructions"] == "Be brief."
    assert c.delete(f"/api/v1/projects/{pid}").json()["deleted"] is True
    assert c.get(f"/api/v1/projects/{pid}").status_code == 404
    assert c.delete(f"/api/v1/projects/{pid}").status_code == 404


def test_validation(env):
    c = env.client_for(env.alice)
    assert c.post("/api/v1/projects", json={"name": ""}).status_code == 422
    assert c.post("/api/v1/projects", json={"name": "   "}).status_code == 422
    assert c.post("/api/v1/projects", json={"name": "x" * 81}).status_code == 422
    assert c.post("/api/v1/projects", json={"name": "ok", "instructions": "y" * 8001}).status_code == 422
    assert c.get("/api/v1/projects/not-a-uuid").status_code == 422


def test_project_limit_per_user(env, monkeypatch):
    monkeypatch.setattr("tests.fake_project_store.MAX_PROJECTS", 2)
    c = env.client_for(env.alice)
    assert c.post("/api/v1/projects", json={"name": "a"}).status_code == 201
    assert c.post("/api/v1/projects", json={"name": "b"}).status_code == 201
    assert c.post("/api/v1/projects", json={"name": "c"}).status_code == 400
    assert env.client_for(env.bob).post("/api/v1/projects", json={"name": "c"}).status_code == 201


def test_another_user_can_never_see_or_change_a_project(env):
    pid = env.client_for(env.alice).post("/api/v1/projects", json={"name": "secret"}).json()["project_id"]
    bob = env.client_for(env.bob)
    assert bob.get("/api/v1/projects").json() == []
    assert bob.get(f"/api/v1/projects/{pid}").status_code == 404
    assert bob.patch(f"/api/v1/projects/{pid}", json={"name": "mine"}).status_code == 404
    assert bob.delete(f"/api/v1/projects/{pid}").status_code == 404
    assert bob.get(f"/api/v1/projects/{pid}/files").status_code == 404
    assert bob.post(f"/api/v1/projects/{pid}/files", json={"name": "a.txt", "mime_type": "text/plain", "data": b64("x")}).status_code == 404
    assert bob.post(f"/api/v1/projects/{pid}/conversations").status_code == 404
    assert bob.get(f"/api/v1/projects/{pid}/conversations").status_code == 404
    assert env.client_for(env.alice).get(f"/api/v1/projects/{pid}").json()["name"] == "secret"


# ── routes: chats in a project ──────────────────────────────────────────────────────────────────────────────────
def test_chats_in_a_project_move_in_and_out_and_survive_the_delete(env):
    c = env.client_for(env.alice)
    pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project_id"]
    made = c.post(f"/api/v1/projects/{pid}/conversations")
    assert made.status_code == 201
    inside = made.json()["conversation_id"]
    loose = c.post("/api/v1/conversations").json()["conversation_id"]
    assert [x["conversation_id"] for x in c.get(f"/api/v1/projects/{pid}/conversations").json()] == [inside]

    assert c.put(f"/api/v1/conversations/{loose}/project", json={"project_id": pid}).status_code == 200
    assert {x["conversation_id"] for x in c.get(f"/api/v1/projects/{pid}/conversations").json()} == {inside, loose}
    assert c.put(f"/api/v1/conversations/{inside}/project", json={"project_id": None}).json()["project_id"] is None
    assert [x["conversation_id"] for x in c.get(f"/api/v1/projects/{pid}/conversations").json()] == [loose]

    assert c.delete(f"/api/v1/projects/{pid}").status_code == 200
    assert c.get(f"/api/v1/conversations/{loose}").status_code == 200          # the chat is still there
    assert env.projects.get_conversation_project_id(env.alice, loose) is None   # and is an ordinary chat again


def test_cannot_move_a_chat_into_or_out_of_someone_elses_project(env):
    alice, bob = env.client_for(env.alice), env.client_for(env.bob)
    alice_project = alice.post("/api/v1/projects", json={"name": "A"}).json()["project_id"]
    bob_chat = bob.post("/api/v1/conversations").json()["conversation_id"]
    alice_chat = alice.post("/api/v1/conversations").json()["conversation_id"]
    assert bob.put(f"/api/v1/conversations/{bob_chat}/project", json={"project_id": alice_project}).status_code == 404
    assert alice.put(f"/api/v1/conversations/{bob_chat}/project", json={"project_id": alice_project}).status_code == 404
    assert bob.put(f"/api/v1/conversations/{alice_chat}/project", json={"project_id": None}).status_code == 404
    assert alice.put(f"/api/v1/conversations/{alice_chat}/project", json={"project_id": str(uuid4())}).status_code == 404


# ── routes: files ───────────────────────────────────────────────────────────────────────────────────────────────
def upload(client, pid, name, text, mime="text/plain"):
    return client.post(f"/api/v1/projects/{pid}/files", json={"name": name, "mime_type": mime, "data": b64(text)})


def test_project_files_upload_list_preview_download_delete(env):
    c = env.client_for(env.alice)
    pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project_id"]
    base = f"/api/v1/projects/{pid}/files"
    assert c.get(base).json() == []
    made = upload(c, pid, "notes.md", "# Notes\nhello", "text/markdown")
    assert made.status_code == 201 and made.json()["path"] == "notes.md"
    assert upload(c, pid, "notes.md", "second").json()["path"] == "notes (2).md"     # never overwrites
    assert [f["path"] for f in c.get(base).json()] == ["notes (2).md", "notes.md"]
    preview = c.get(f"{base}/content", params={"path": "notes.md"}).json()
    assert preview["is_text"] and preview["content"] == "# Notes\nhello"
    dl = c.get(f"{base}/download", params={"path": "notes.md"})
    assert dl.content == b"# Notes\nhello"
    assert dl.headers["content-disposition"].startswith("attachment;") and dl.headers["x-content-type-options"] == "nosniff"
    assert c.delete(base, params={"path": "notes.md"}).status_code == 200
    assert c.delete(base, params={"path": "notes.md"}).status_code == 404
    assert c.get(f"{base}/download", params={"path": "notes.md"}).status_code == 404


def test_file_type_and_path_rules(env):
    c = env.client_for(env.alice)
    pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project_id"]
    assert c.post(f"/api/v1/projects/{pid}/files", json={"name": "a.exe", "mime_type": "application/octet-stream",
                                                         "data": b64("MZ\x00\x01")}).status_code == 422
    assert c.post(f"/api/v1/projects/{pid}/files", json={"name": "fake.png", "mime_type": "image/png",
                                                         "data": b64("not an image")}).status_code == 422
    base = f"/api/v1/projects/{pid}/files"
    for bad in ("../x", "/etc/passwd", "..%2F..%2Fx", ".hidden"):
        assert c.get(f"{base}/content", params={"path": bad}).status_code in (400, 404)
        assert c.get(f"{base}/download", params={"path": bad}).status_code in (400, 404)
    assert upload(c, pid, "../../evil.txt", "x").json()["path"] == "evil.txt"       # a path in the name is reduced to a name
    assert not (env.root / "evil.txt").exists()


def test_project_file_limits(env, monkeypatch):
    monkeypatch.setattr(project_service, "MAX_PROJECT_FILES", 2)
    c = env.client_for(env.alice)
    pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project_id"]
    assert upload(c, pid, "a.txt", "1").status_code == 201
    assert upload(c, pid, "b.txt", "2").status_code == 201
    assert upload(c, pid, "c.txt", "3").status_code == 400
    monkeypatch.setattr(project_service, "MAX_PROJECT_FILES", 20)
    monkeypatch.setattr(project_service, "MAX_PROJECT_BYTES", 1000)
    assert upload(c, pid, "big.txt", "x" * 2000).status_code == 400


def test_deleting_a_project_removes_its_files_and_files_are_private(env):
    alice, bob = env.client_for(env.alice), env.client_for(env.bob)
    pid = alice.post("/api/v1/projects", json={"name": "P"}).json()["project_id"]
    upload(alice, pid, "a.txt", "private")
    folder = Workspace(env.alice, f"project-{pid}", root=env.root).base
    assert folder.is_dir()
    assert bob.get(f"/api/v1/projects/{pid}/files/content", params={"path": "a.txt"}).status_code == 404
    assert alice.delete(f"/api/v1/projects/{pid}").status_code == 200
    assert not folder.exists()


def test_project_files_are_not_in_a_chat_workspace_listing(env):
    c = env.client_for(env.alice)
    pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project_id"]
    upload(c, pid, "a.txt", "x")
    cid = c.post(f"/api/v1/projects/{pid}/conversations").json()["conversation_id"]
    assert c.get(f"/api/v1/conversations/{cid}/workspace").json() == []


# ── the real store, driven through a tiny fake Supabase client ──────────────────────────────────────────────────
class FakeQuery:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.op, self.payload, self.want_count, self._limit = db, name, [], "select", None, False, None

    def select(self, columns="*", count=None):
        self.op, self.want_count = "select", bool(count)
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, changes):
        self.op, self.payload = "update", changes
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def order(self, *a, **k):
        return self

    def limit(self, n):
        self._limit = n
        return self

    def execute(self):
        rows = self.db.setdefault(self.name, [])
        if self.op == "insert":
            rows.append(dict(self.payload))
            return SimpleNamespace(data=[dict(self.payload)], count=None)
        hit = [r for r in rows if all(r.get(c) == v for c, v in self.filters)]
        if self.op == "update":
            for r in hit:
                r.update(self.payload)
        elif self.op == "delete":
            for r in hit:
                rows.remove(r)
        return SimpleNamespace(data=[dict(r) for r in hit][: self._limit], count=len(hit) if self.want_count else None)


class FakeSupabase:
    def __init__(self):
        self.db = {}

    def table(self, name):
        return FakeQuery(self.db, name)


@pytest.fixture
def store():
    client = FakeSupabase()
    owner = str(uuid4())
    chat_id = str(uuid4())
    client.db["conversations"] = [{"id": chat_id, "owner_id": owner, "title": "T", "created_at": "c", "updated_at": "u", "project_id": None}]
    return ProjectStore(client), owner, chat_id, client


def test_store_crud_and_ownership(store):
    s, owner, _, _ = store
    project = s.create_project(owner, " My  project ", "  rules  ")
    assert project["name"] == "My project" and project["instructions"] == "rules"
    pid = project["project_id"]
    assert s.update_project(owner, pid, instructions="new")["instructions"] == "new"
    assert [p["project_id"] for p in s.list_projects(owner)] == [pid]
    other = str(uuid4())
    for call in (lambda: s.get_project(other, pid), lambda: s.update_project(other, pid, name="x")):
        with pytest.raises(ProjectNotFoundError):
            call()
    assert s.list_projects(other) == [] and s.delete_project(other, pid) is False
    with pytest.raises(ProjectNotFoundError):
        s.get_project(owner, "not-a-uuid")
    assert s.delete_project(owner, pid) is True


def test_store_validation_and_limit(store, monkeypatch):
    s, owner, _, _ = store
    for bad in ("", "   ", "x" * 81):
        with pytest.raises(ProjectError):
            s.create_project(owner, bad)
    with pytest.raises(ProjectError):
        s.create_project(owner, "ok", "y" * 8001)
    monkeypatch.setattr(project_service, "MAX_PROJECTS", 1)
    s.create_project(owner, "one")
    with pytest.raises(ProjectError):
        s.create_project(owner, "two")


def test_store_chat_assignment(store):
    s, owner, chat_id, client = store
    pid = s.create_project(owner, "P")["project_id"]
    assert s.get_conversation_project_id(owner, chat_id) is None
    s.set_conversation_project(owner, chat_id, pid)
    assert s.get_conversation_project_id(owner, chat_id) == pid
    assert [c["conversation_id"] for c in s.list_project_conversations(owner, pid)] == [chat_id]
    stranger = str(uuid4())
    with pytest.raises(ConversationNotFoundError):
        s.set_conversation_project(stranger, chat_id, None)
    with pytest.raises(ProjectNotFoundError):
        s.set_conversation_project(owner, chat_id, str(uuid4()))
    with pytest.raises(ConversationNotFoundError):
        s.get_conversation_project_id(stranger, chat_id)
    s.set_conversation_project(owner, chat_id, None)
    assert s.get_conversation_project_id(owner, chat_id) is None


def test_real_store_chat_project_map_only_has_this_owners_tagged_chats(store):
    s, owner, chat_id, client = store
    other = str(uuid4())
    client.db["conversations"] += [{"id": other, "owner_id": str(uuid4()), "title": "X", "created_at": "c", "updated_at": "u", "project_id": str(uuid4())}]
    assert s.chat_project_map(owner) == {}
    project = s.create_project(owner, "P")
    s.set_conversation_project(owner, chat_id, project["project_id"])
    assert s.chat_project_map(owner) == {chat_id: project["project_id"]}
    assert s.chat_project_map(str(uuid4())) == {}
