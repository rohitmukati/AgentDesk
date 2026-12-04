"""Attachments end to end: HTTP request -> agent call -> response -> saved turn -> chat history; plus the body-size guard."""
import asyncio
import base64
from types import SimpleNamespace
from uuid import UUID

import pytest

import app.main as api_main
import app.services.agent_service as agent_service
from app.agents import chat_tools
from app.api.schemas import AgentRequest
from app.core.body_limit import BodySizeLimitMiddleware
from app.services.chat_memory import ChatMemoryStore
from tests.agent_fakes import install_fake_agent
from tests.test_api import FakeGraph, client, configure_keys  # noqa: F401  (fixtures)
from tests.test_streaming import FakeStreamingLLM, _collect, install_fake_langchain, parse_events, setup_store

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def png_item(name="shot.png"):
    return {"name": name, "mime_type": "image/png", "data": b64(PNG)}


# ── HTTP ────────────────────────────────────────────────────────────────────

def test_agent_endpoint_passes_files_to_the_agent_and_returns_only_their_metadata(monkeypatch, client):  # noqa: F811
    configure_keys(monkeypatch)
    seen = {}

    def runner(request, owner_id, conversation_id, context, request_id, slot_claimed):
        seen["files"] = request.prepared_attachments()
        return {"route": "chat", "final_response": "It is a screenshot."}

    monkeypatch.setattr(agent_service, "_run_main_agent_once", runner)
    response = client.post("/api/v1/agent", json={"query": "what is this?", "attachments": [png_item()]})
    assert response.status_code == 200
    body = response.json()
    assert [f.name for f in seen["files"]] == ["shot.png"] and seen["files"][0].kind == "image"
    assert body["attachments"] == [{"name": "shot.png", "mime_type": "image/png", "size": len(PNG)}]
    assert b64(PNG) not in response.text                                  # the content is never echoed back

    history = client.get(f"/api/v1/conversations/{body['conversation_id']}").json()
    user_message, assistant_message = history["messages"]
    assert user_message["attachments"] == body["attachments"]             # shown on the user's message
    assert assistant_message["attachments"] == []


def test_a_spoofed_file_is_a_422_that_does_not_echo_the_upload(monkeypatch, client):  # noqa: F811
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph())
    fake = {"name": "a.png", "mime_type": "image/png", "data": b64(b"<html>" + b"A" * 5000)}
    response = client.post("/api/v1/agent", json={"query": "x", "attachments": [fake]})
    assert response.status_code == 422
    assert "not really" in response.json()["detail"] and "AAAA" not in response.text


def test_requests_without_attachments_are_stored_exactly_as_before(monkeypatch, client):  # noqa: F811
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph())
    body = client.post("/api/v1/agent", json={"query": "Hello"}).json()
    assert body["attachments"] == []
    history = client.get(f"/api/v1/conversations/{body['conversation_id']}").json()
    assert all(m["attachments"] == [] for m in history["messages"])


def test_non_streaming_format_only_follow_up_is_not_swallowed_when_it_carries_a_file(monkeypatch, client):  # noqa: F811
    import app.api.routes as api_routes

    configure_keys(monkeypatch)
    called = []

    def runner(request, owner_id, conversation_id, context, request_id, slot_claimed):
        called.append(request.prepared_attachments())
        return {"route": "chat", "final_response": "Used the file."}

    monkeypatch.setattr(agent_service, "_run_main_agent_once", runner)
    conversation_id = client.post("/api/v1/agent", json={"query": "Research X"}).json()["conversation_id"]
    called.clear()
    report = ("# Report\n\n" + "Findings paragraph. " * 12).strip()
    api_routes.get_chat_store().append_turn(conversation_id, "Research X", report, {"route": "research", "export_markdown": report, "export_title": "Report"})

    shortcut = client.post("/api/v1/agent", json={"query": "give me in pdf format", "conversation_id": conversation_id}).json()
    assert called == [] and shortcut["requested_exports"] == ["pdf"]      # no file: the saved report is converted
    real = client.post("/api/v1/agent", json={"query": "give me in pdf format", "conversation_id": conversation_id,
                                              "attachments": [png_item()]}).json()
    assert len(called) == 1 and real["final_response"] == "Used the file."  # with a file: the agent runs


# ── streaming path ──────────────────────────────────────────────────────────

def stream(monkeypatch, tmp_path, query, attachments, fake_agent, *, seed=None):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, FakeStreamingLLM())
    monkeypatch.setattr(agent_service.connector_service, "load_session", lambda owner: None)
    monkeypatch.setattr(agent_service, "tools_available", lambda s: True)
    monkeypatch.setattr(agent_service, "run_chat_agent", fake_agent)
    if seed:
        store.append_turn(conversation_id, *seed)
    request = AgentRequest(query=query, conversation_id=UUID(conversation_id), attachments=attachments)
    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, "owner-a", conversation_id)))
    return parse_events(frames), store, conversation_id


def test_stream_gives_the_agent_the_files_and_saves_their_metadata(monkeypatch, tmp_path):
    seen = {}

    def fake_agent(session, message, config, *, on_token=None, attachments=None, **_):
        seen["attachments"] = attachments
        on_token("A screenshot.")
        return chat_tools.ChatAnswer(text="A screenshot.")

    events, store, conversation_id = stream(monkeypatch, tmp_path, "what is this?", [png_item()], fake_agent)
    assert [a.name for a in seen["attachments"]] == ["shot.png"]
    done = next(d for n, d in events if n == "done")
    assert done["attachments"] == [{"name": "shot.png", "mime_type": "image/png", "size": len(PNG)}]
    messages, _ = store.get_messages("owner-a", conversation_id)
    assert messages[0]["attachments"] == done["attachments"]


def test_small_talk_with_a_file_still_reaches_the_agent(monkeypatch, tmp_path):
    called = []

    def fake_agent(session, message, config, *, on_token=None, attachments=None, **_):
        called.append(attachments)
        on_token("ok")
        return chat_tools.ChatAnswer(text="ok")

    stream(monkeypatch, tmp_path, "hi", [png_item()], fake_agent)
    assert len(called) == 1 and len(called[0]) == 1          # "hi" alone is small talk and skips the loop; "hi"+image is not


def test_a_format_only_follow_up_is_not_swallowed_when_it_carries_a_file(monkeypatch, tmp_path):
    report = ("# Report\n\n" + "Findings paragraph. " * 12).strip()
    seed = ("Research X", report, {"route": "research", "export_markdown": report, "export_title": "Report"})
    called = []

    def fake_agent(session, message, config, *, on_token=None, attachments=None, **_):
        called.append(True)
        on_token("Used the file.")
        return chat_tools.ChatAnswer(text="Used the file.")

    events, _, _ = stream(monkeypatch, tmp_path, "give me in pdf format", [], fake_agent, seed=seed)
    assert called == []                                                   # without a file: the shortcut converts the saved report
    assert next(d for n, d in events if n == "done")["requested_exports"] == ["pdf"]
    events, _, _ = stream(monkeypatch, tmp_path, "give me in pdf format", [png_item()], fake_agent, seed=seed)
    assert called == [True]                                               # with a file: it is a real request for the agent
    assert next(d for n, d in events if n == "done")["final_response"] == "Used the file."


# ── chat history (the real store, not the in-memory double) ──────────────────

class StubMessages:
    def __init__(self, rows):
        self.rows = rows

    def table(self, name):
        return self

    def select(self, *a, **k):
        return self

    def eq(self, *a, **k):
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def execute(self):
        return SimpleNamespace(data=list(reversed(self.rows)))


class StoreUnderTest(ChatMemoryStore):
    def get_conversation(self, owner_id, conversation_id):
        return {}

    def _usage_reports(self, owner_id, conversation_id):
        return {}


def test_real_store_shows_the_files_on_the_user_row_and_tolerates_old_rows():
    info = [{"name": "shot.png", "mime_type": "image/png", "size": 72}]
    rows = [
        {"id": 1, "role": "user", "content": "old question", "metadata_json": {}, "created_at": "t"},
        {"id": 2, "role": "assistant", "content": "old answer", "metadata_json": None, "created_at": "t"},
        {"id": 3, "role": "user", "content": "what is this?", "metadata_json": {}, "created_at": "t"},
        {"id": 4, "role": "assistant", "content": "A screenshot.", "metadata_json": {"attachments": info}, "created_at": "t"},
    ]
    messages, older = StoreUnderTest(StubMessages(rows)).get_messages("o", "c")
    assert [m["attachments"] for m in messages] == [[], [], info, []]
    assert older is False


# ── the request-size guard ──────────────────────────────────────────────────

async def _call(middleware, *, headers=(), chunks=()):
    sent = []
    queue = list(chunks) or [b""]

    async def receive():
        body = queue.pop(0) if queue else b""
        return {"type": "http.request", "body": body, "more_body": bool(queue)}

    async def send(message):
        sent.append(message)

    await middleware({"type": "http", "path": "/x", "headers": list(headers)}, receive, send)
    return sent


def make_app(consumed):
    async def app(scope, receive, send):
        more = True
        while more:
            message = await receive()
            consumed.append(len(message["body"]))
            more = message.get("more_body", False)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
    return app


def test_a_declared_content_length_over_the_limit_is_refused_before_the_app_runs():
    consumed = []
    sent = asyncio.run(_call(BodySizeLimitMiddleware(make_app(consumed), max_bytes=100), headers=[(b"content-length", b"101")]))
    assert sent[0]["status"] == 413 and consumed == []


def test_a_chunked_body_over_the_limit_is_refused_when_it_passes_the_limit():
    consumed = []
    sent = asyncio.run(_call(BodySizeLimitMiddleware(make_app(consumed), max_bytes=100), chunks=[b"x" * 60, b"x" * 60]))
    assert sent[0]["status"] == 413


def test_a_body_within_the_limit_passes_through():
    consumed = []
    sent = asyncio.run(_call(BodySizeLimitMiddleware(make_app(consumed), max_bytes=100), headers=[(b"content-length", b"50")], chunks=[b"x" * 50]))
    assert sent[0]["status"] == 200 and sum(consumed) == 50


def test_the_real_app_has_the_size_guard_installed_and_it_covers_attachments():
    assert any(m.cls is BodySizeLimitMiddleware for m in api_main.app.user_middleware)
    from app.core import attachments, body_limit
    # a full set of attachments (base64 adds 4/3) must fit under the default request limit
    assert attachments.MAX_TOTAL_BYTES * 4 // 3 < body_limit.MAX_REQUEST_BODY_BYTES
