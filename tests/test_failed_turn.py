"""A run that fails half-way (for example "model overloaded") is kept in the chat history, in English, so a refresh does not make the
conversation disappear while its files stay in the workspace. A run that failed before doing anything is not saved."""
import asyncio
import time
from uuid import UUID, uuid4

import pytest

import app.services.agent_service as agent_service
from app.api.schemas import AgentRequest
from app.services.workspace import get_workspace
from tests.fake_store import InMemoryChatStore
from tests.test_api import client  # noqa: F401  (the `client` fixture)
from tests.test_api import configure_keys
from tests.test_streaming import FakeChunk, _collect, install_fake_langchain, parse_events, plain_chat

OWNER = "owner-f"


@pytest.fixture(autouse=True)
def workspace_root(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "false")


def new_chat(monkeypatch, tools=True):
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true" if tools else "false")
    store = InMemoryChatStore()
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: store)
    return store, store.ensure_conversation(OWNER, None)


def call(store, conversation_id, **kw):
    args = dict(request=AgentRequest(query="Build a todo API", conversation_id=UUID(conversation_id)), request_id=uuid4(),
                conversation_id=conversation_id, owner_id=OWNER, route="chat", reason="The AI model is overloaded right now.",
                started=time.perf_counter(), usage_session=None, files_before={})
    args.update(kw)
    return agent_service._save_failed_turn(store, **args)


def messages(store, conversation_id):
    return store.get_messages(OWNER, conversation_id)[0]


def test_saves_the_question_and_an_english_note_with_the_files_made_before_the_failure(monkeypatch):
    store, conversation_id = new_chat(monkeypatch)
    before = {}
    ws = get_workspace(OWNER, conversation_id)
    ws.write_text("todoapi/app/main.py", "print(1)")
    ws.write_text("todoapi/README.md", "# todo")
    assert call(store, conversation_id, files_before=before) is True
    user, assistant = messages(store, conversation_id)
    assert user["content"] == "Build a todo API" and user["role"] == "user"
    text = assistant["content"]
    assert "The answer could not be finished: The AI model is overloaded right now._" in text
    assert "todoapi/app/main.py" in text and "todoapi/README.md" in text and 'Send "continue"' in text
    assert text.isascii()      # nothing but plain English text is added


def test_partial_answer_text_is_kept(monkeypatch):
    store, conversation_id = new_chat(monkeypatch)
    assert call(store, conversation_id, partial_text="Here is the start of the answer") is True
    text = messages(store, conversation_id)[-1]["content"]
    assert text.startswith("Here is the start of the answer") and "could not be finished" in text


def test_a_run_that_produced_nothing_is_not_saved(monkeypatch):
    store, conversation_id = new_chat(monkeypatch)
    assert call(store, conversation_id) is False
    assert messages(store, conversation_id) == []


def test_uploads_and_saved_web_pages_do_not_count_as_produced_files(monkeypatch):
    store, conversation_id = new_chat(monkeypatch)
    ws = get_workspace(OWNER, conversation_id)
    ws.write_text("uploads/notes.txt", "x")
    ws.write_text("web_pages/page.md", "x")
    assert call(store, conversation_id) is False


def test_saving_never_raises(monkeypatch):
    store, conversation_id = new_chat(monkeypatch)
    monkeypatch.setattr(agent_service, "_persist_response", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("database down")))
    assert call(store, conversation_id, partial_text="text") is False


class FailsAfterPartial:
    async def astream(self, messages, config=None):
        yield FakeChunk("Partial answer. ")
        raise RuntimeError("503 UNAVAILABLE: The model is overloaded. Please try again later.")


class FailsAtOnce:
    async def astream(self, messages, config=None):
        raise RuntimeError("503 UNAVAILABLE: The model is overloaded. Please try again later.")
        yield  # pragma: no cover


def test_stream_failure_after_some_text_keeps_the_turn(monkeypatch):
    store, conversation_id = new_chat(monkeypatch, tools=False)
    install_fake_langchain(monkeypatch, FailsAfterPartial())
    plain_chat(monkeypatch)
    request = AgentRequest(query="Tell me something", conversation_id=UUID(conversation_id))
    events = parse_events(asyncio.run(_collect(agent_service.stream_agent_events(request, OWNER, conversation_id))))
    assert [name for name, _ in events][-1] == "error" and "overloaded" in events[-1][1]["message"].lower()
    user, assistant = messages(store, conversation_id)
    assert user["content"] == "Tell me something"
    assert assistant["content"].startswith("Partial answer.") and "could not be finished" in assistant["content"]


def test_stream_failure_before_any_output_saves_nothing(monkeypatch):
    store, conversation_id = new_chat(monkeypatch, tools=False)
    install_fake_langchain(monkeypatch, FailsAtOnce())
    plain_chat(monkeypatch)
    request = AgentRequest(query="Tell me something", conversation_id=UUID(conversation_id))
    events = parse_events(asyncio.run(_collect(agent_service.stream_agent_events(request, OWNER, conversation_id))))
    assert events[-1][0] == "error"
    assert messages(store, conversation_id) == []


def test_non_streaming_failure_after_files_were_made_keeps_the_turn(monkeypatch, client):  # noqa: F811
    configure_keys(monkeypatch)
    monkeypatch.setattr(agent_service, "tools_available", lambda s: True)
    monkeypatch.setattr(agent_service, "files_made_since", lambda owner, conv, before: ["todoapi.zip"])

    def boom(session, message, config, **kw):
        raise RuntimeError("503 UNAVAILABLE: The model is overloaded. Please try again later.")

    monkeypatch.setattr(agent_service, "run_chat_agent", boom)
    response = client.post("/api/v1/agent", json={"query": "Build a todo API"})
    assert response.status_code == 502
    conversation_id = client.get("/api/v1/conversations").json()[0]["conversation_id"]
    history = client.get(f"/api/v1/conversations/{conversation_id}").json()["messages"]
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert "todoapi.zip" in history[-1]["content"] and "could not be finished" in history[-1]["content"]
