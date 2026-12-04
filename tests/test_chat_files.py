from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.api.routes as api_routes
import app.main as api
import app.services.agent_service as agent_service
from app.services import file_service
from tests.fake_store import InMemoryChatStore

MD = "## Overview\n- point one\n- point two\n"


@pytest.fixture
def env(monkeypatch):
    import app.core.jwt as jwt_service
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", "test-only-signing-secret-at-least-32-bytes-long")
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: store)

    rows = {}

    def record(owner, cid, fmt, title, md, sources):
        key = (cid, fmt, md)
        rows.setdefault(key, {"id": str(uuid4()), "owner_id": owner, "format": fmt, "title": title,
                              "filename": f"{title.lower()}.{fmt}", "created_at": "2026-10-22T10:00:00Z",
                              "markdown": md, "sources": sources, "cid": cid})
        return rows[key]

    monkeypatch.setattr(file_service, "record_file", record)
    monkeypatch.setattr(file_service, "list_files", lambda o, c: [r for r in rows.values() if r["owner_id"] == o and r["cid"] == c])
    monkeypatch.setattr(file_service, "get_file", lambda o, f: next((r for r in rows.values() if r["id"] == f and r["owner_id"] == o), None))
    monkeypatch.setattr(file_service, "delete_file",
                        lambda o, f: bool([rows.pop(k) for k, r in list(rows.items()) if r["id"] == f and r["owner_id"] == o]))

    def client_for(owner):
        token = jwt_service.create_access_token({"id": owner, "email": "u@example.com"})
        return TestClient(api.app, headers={"Authorization": f"Bearer {token}"})

    owner = str(uuid4())
    return client_for, owner, store, rows


def test_export_with_conversation_lists_downloads_and_deletes(env):
    client_for, owner, store, _ = env
    client = client_for(owner)
    cid = store.ensure_conversation(owner, None)
    body = {"format": "csv", "title": "Solar", "markdown": MD, "conversation_id": cid}
    assert client.post("/api/v1/export", json=body).status_code == 200
    client.post("/api/v1/export", json=body)  # same content again -> still one file

    files = client.get(f"/api/v1/conversations/{cid}/files").json()
    assert [f["format"] for f in files] == ["csv"]
    preview = client.get(f"/api/v1/files/{files[0]['id']}/preview")
    assert preview.status_code == 200
    assert preview.json()["markdown"] == MD.strip()
    assert preview.json()["format"] == "csv"
    dl = client.get(f"/api/v1/files/{files[0]['id']}/download")
    assert dl.status_code == 200 and b"point one" in dl.content
    assert client.delete(f"/api/v1/files/{files[0]['id']}").status_code == 200
    assert client.get(f"/api/v1/conversations/{cid}/files").json() == []
    assert client.get(f"/api/v1/files/{files[0]['id']}/download").status_code == 404


def test_other_users_cannot_see_or_download_files(env):
    client_for, owner, store, _ = env
    cid = store.ensure_conversation(owner, None)
    mine = client_for(owner)
    mine.post("/api/v1/export", json={"format": "md", "title": "T", "markdown": MD, "conversation_id": cid})
    file_id = mine.get(f"/api/v1/conversations/{cid}/files").json()[0]["id"]

    other = client_for(str(uuid4()))
    assert other.get(f"/api/v1/conversations/{cid}/files").status_code == 404
    assert other.get(f"/api/v1/files/{file_id}/download").status_code == 404
    assert other.get(f"/api/v1/files/{file_id}/preview").status_code == 404
    assert other.delete(f"/api/v1/files/{file_id}").status_code == 404
    assert other.post("/api/v1/export", json={"format": "md", "markdown": MD, "conversation_id": cid}).status_code == 404


def test_export_without_conversation_stays_stateless(env):
    client_for, owner, _, rows = env
    assert client_for(owner).post("/api/v1/export", json={"format": "md", "markdown": MD}).status_code == 200
    assert rows == {}


def test_files_requested_in_words_are_recorded(env, monkeypatch):
    _, owner, store, rows = env
    from app.api.schemas import AgentResponse
    response = AgentResponse(
        request_id=uuid4(), conversation_id=uuid4(), query="solar report as pdf and ppt", route="research",
        final_response=MD, sources=[], requested_exports=["pdf", "pptx"], elapsed_ms=1,
    )
    agent_service._record_requested_files(owner, response)
    assert sorted(r["format"] for r in rows.values()) == ["pdf", "pptx"]


def test_format_followup_reuses_previous_report(env):
    _, owner, store, _ = env
    cid = store.ensure_conversation(owner, None)
    report = "# AI Engineer Report\n\n## Overview\n" + ("AI engineering builds useful production systems. " * 30)
    store.append_turn(cid, "research AI engineer", report, {
        "route": "research", "sources": [], "export_markdown": report, "export_title": "AI Engineer Report",
    })
    found = agent_service._find_previous_report(store, owner, cid)
    assert found is not None
    assert found["markdown"] == report
    assert found["title"] == "AI Engineer Report"


def test_format_followup_finds_legacy_report_and_skips_docx_instructions(env):
    _, owner, store, _ = env
    cid = store.ensure_conversation(owner, None)
    report = "# AI Engineer Report\n\n## Executive Summary\n" + ("AI engineers design reliable systems.\n\n" * 80) + "\n## Roadmap\nLearn Python and deploy real projects."
    store.append_turn(cid, "research AI engineer", report, {"route": "research", "sources": []})
    store.append_turn(cid, "give me in docx format", "Option 1: Generate the .docx using Python\n\n```python\nprint('script')\n```", {"route": "chat", "sources": []})
    store.append_turn(cid, "now give me in csv file", "Domain\tCategory\tValue\nSkills\tStack\tPython", {"route": "chat", "sources": []})

    found = agent_service._find_previous_report(store, owner, cid)
    assert found is not None
    assert found["markdown"] == report
    assert found["title"] == "AI Engineer Report"
