import asyncio
import json
import sys
import types
from types import SimpleNamespace
from uuid import UUID

import app.services.agent_service as agent_service
import app.services.chat_memory as chat_memory
from app.api.schemas import AgentRequest
from tests.fake_store import InMemoryChatStore


class FakeMessage:
    def __init__(self, content):
        self.content = content


class FakeChunk:
    def __init__(self, content):
        self.content = content




class FakeStreamingLLM:
    async def astream(self, messages, config=None):
        yield FakeChunk("Hello ")
        yield FakeChunk("there!")




def install_fake_research(monkeypatch, *, text="A report with sources.", delay=0.0, hang=False, sources=None):
    """Replace the Deep Research pipeline (a tool call of the main agent) with a scripted one.

    The fake runs in the worker thread exactly like the real pipeline: it reports progress through the same callback
    (which raises RunCancelled after the user pressed Stop) and returns the result dict the loop expects."""
    import time

    monkeypatch.setattr(agent_service, "deep_engine_available", lambda: True)

    def fake(*, topic, research_query, conversation_context="", config=None):
        callback = (config or {}).get("configurable", {}).get("progress_callback") or (lambda event: None)
        callback({
            "id": "search-1", "stage": "searching", "title": "Tavily Search",
            "detail": "Searching official documentation.", "status": "started",
            "tool": "Tavily Search", "query": "official docs",
        })
        while hang:  # a quiet, endless run: only the Stop button ends it (progress raises RunCancelled)
            time.sleep(0.01)
            callback({"id": "tick", "stage": "searching", "title": "Working", "status": "started"})
        time.sleep(delay)
        return {
            "route": "research", "final_response": text, "research_attempts": 2, "review_approved": True,
            "review_summary": "Complete",
            "sources": sources if sources is not None else [
                {"title": "Docs", "url": "https://docs.example.org", "snippet": "Documentation"}],
        }

    monkeypatch.setattr(agent_service, "run_research_task", fake)


def install_fake_langchain(monkeypatch, llm):
    package = types.ModuleType("langchain_core")
    package.__path__ = []
    messages = types.ModuleType("langchain_core.messages")
    messages.HumanMessage = FakeMessage
    messages.SystemMessage = FakeMessage
    monkeypatch.setitem(sys.modules, "langchain_core", package)
    monkeypatch.setitem(sys.modules, "langchain_core.messages", messages)
    llm_module = types.ModuleType("app.llm.gemini")
    llm_module.llm = llm
    llm_module.light_llm = llm
    llm_module.think_llm = llm
    monkeypatch.setitem(sys.modules, "app.llm.gemini", llm_module)


def parse_events(frames):
    parsed = []
    for frame in frames:
        lines = frame.strip().splitlines()
        if not lines:
            continue
        event = next((line[6:].strip() for line in lines if line.startswith("event:")), "message")
        data_line = next((line[5:].strip() for line in lines if line.startswith("data:")), "{}")
        parsed.append((event, json.loads(data_line)))
    return parsed


def plain_chat(monkeypatch):
    """No connectors and no web search: chat is answered by the plain streaming model (with its fallback)."""
    monkeypatch.setattr(agent_service, "tools_available", lambda session: False)


def setup_store(tmp_path, monkeypatch):
    store = InMemoryChatStore()
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: store)
    conversation_id = store.ensure_conversation("owner-a", None)
    return store, conversation_id


def test_chat_stream_emits_tokens_and_persists_turn(tmp_path, monkeypatch):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, FakeStreamingLLM())
    plain_chat(monkeypatch)
    request = AgentRequest(query="Hello", conversation_id=UUID(conversation_id))

    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, "owner-a", conversation_id)))
    events = parse_events(frames)
    token_text = "".join(data["text"] for name, data in events if name == "token")
    done = next(data for name, data in events if name == "done")
    messages, _ = store.get_messages("owner-a", conversation_id)

    assert token_text == "Hello there!"
    assert done["route"] == "chat"
    assert done["conversation_id"] == conversation_id
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[-1]["content"] == "Hello there!"


def test_docx_followup_converts_previous_report_without_calling_the_llm(tmp_path, monkeypatch):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    report = "# AI Engineer Report\n\n## Overview\n" + ("AI engineers ship reliable production applications. " * 30)
    source = {"title": "Engineering guide", "url": "https://docs.example.org/ai", "snippet": "Guide"}
    store.append_turn(conversation_id, "research AI engineer", report, {
        "route": "research", "sources": [source], "export_markdown": report, "export_title": "AI Engineer Report",
    })
    saved = []
    monkeypatch.setattr(agent_service.file_service, "record_file", lambda owner, cid, fmt, title, markdown, sources: saved.append((fmt, title, markdown, sources)) or {})
    request = AgentRequest(query="and then give me in docx format", conversation_id=UUID(conversation_id))

    # No fake LangChain modules are installed: a successful test proves this is handled as a file conversion.
    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, "owner-a", conversation_id)))
    events = parse_events(frames)
    done = next(data for name, data in events if name == "done")
    messages, _ = store.get_messages("owner-a", conversation_id)

    assert done["requested_exports"] == ["docx"]
    assert done["export_title"] == "AI Engineer Report"
    assert done["export_markdown"] == report
    assert "Word document" in done["final_response"]
    assert saved and saved[0][:3] == ("docx", "AI Engineer Report", report)
    assert messages[-1]["export_markdown"] == report


def test_research_stream_emits_progress_sources_and_final_text(tmp_path, monkeypatch):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, FakeStreamingLLM())
    install_fake_research(monkeypatch)
    request = AgentRequest(query="Research the docs", conversation_id=UUID(conversation_id), research_mode="deep")

    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, "owner-a", conversation_id)))
    events = parse_events(frames)
    token_text = "".join(data["text"] for name, data in events if name == "token")
    done = next(data for name, data in events if name == "done")
    messages, _ = store.get_messages("owner-a", conversation_id)

    assert token_text == "A report with sources."
    assert done["route"] == "research"
    assert done["sources"][0]["url"] == "https://docs.example.org"
    assert any(name == "status" for name, _ in events)
    activities = [data for name, data in events if name == "activity"]
    assert any(activity.get("tool") == "Tavily Search" for activity in activities)
    assert messages[-1]["content"] == "A report with sources."


async def _collect(generator):
    return [frame async for frame in generator]




def test_research_stream_sends_heartbeats_during_quiet_model_calls(tmp_path, monkeypatch):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, FakeStreamingLLM())
    install_fake_research(monkeypatch, delay=0.1, sources=[])
    monkeypatch.setattr(agent_service, "STREAM_HEARTBEAT_INTERVAL_SECONDS", 0.005)
    request = AgentRequest(query="Research the docs", conversation_id=UUID(conversation_id), research_mode="deep")

    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, "owner-a", conversation_id)))
    events = parse_events(frames)

    assert any(name == "heartbeat" for name, _ in events)
    assert any(name == "done" for name, _ in events)


class SlowStreamingLLM:
    async def astream(self, messages, config=None):
        await asyncio.sleep(0.04)
        yield FakeChunk("First token")


def test_chat_stream_sends_heartbeats_before_first_token(tmp_path, monkeypatch):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, SlowStreamingLLM())
    plain_chat(monkeypatch)
    monkeypatch.setattr(agent_service, "STREAM_HEARTBEAT_INTERVAL_SECONDS", 0.005)
    request = AgentRequest(query="Hello", conversation_id=UUID(conversation_id))

    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, "owner-a", conversation_id)))
    events = parse_events(frames)
    token_text = "".join(data["text"] for name, data in events if name == "token")

    assert token_text == "First token"
    assert any(name == "heartbeat" for name, _ in events)
    assert any(name == "done" for name, _ in events)


class EndlessStreamingLLM:
    async def astream(self, messages, config=None):
        yield FakeChunk("Partial ")
        await asyncio.sleep(30)
        yield FakeChunk("never reached")


def test_cancelled_chat_stream_saves_partial_turn(tmp_path, monkeypatch):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, EndlessStreamingLLM())
    plain_chat(monkeypatch)
    request = AgentRequest(query="Tell me something long", conversation_id=UUID(conversation_id))

    async def scenario():
        generator = agent_service.stream_agent_events(request, "owner-a", conversation_id)

        async def consume():
            async for _ in generator:
                pass

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    messages, _ = store.get_messages("owner-a", conversation_id)

    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[-1]["content"].startswith("Partial")
    assert "stopped" in messages[-1]["content"].lower()




def test_cancelled_research_stream_stops_research_and_saves_note(tmp_path, monkeypatch):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, FakeStreamingLLM())
    install_fake_research(monkeypatch, hang=True)
    request = AgentRequest(query="Research the docs", conversation_id=UUID(conversation_id), research_mode="deep")
    created = []
    real_create_task = asyncio.create_task

    def tracking_create_task(coro, *args, **kwargs):
        task = real_create_task(coro, *args, **kwargs)
        created.append(task)
        return task

    monkeypatch.setattr(agent_service.asyncio, "create_task", tracking_create_task)

    async def scenario():
        async def consume():
            async for _ in agent_service.stream_agent_events(request, "owner-a", conversation_id):
                pass

        task = real_create_task(consume())
        await asyncio.sleep(0.15)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    messages, _ = store.get_messages("owner-a", conversation_id)

    assert messages[-1]["content"].startswith("_Research stopped")
    assert messages[-1]["route"] == "research"
    assert all(task.done() for task in created)
