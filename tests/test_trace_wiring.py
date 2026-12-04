"""The API passes LangSmith trace configuration to the agent on every path.

These are wiring tests: they do not check what LangSmith receives (tests/test_tracing.py does) but that the
production code actually asks for it. Without them tracing can be silently dropped by a refactor, and nobody
notices until a production trace is needed.
"""
import asyncio
from uuid import UUID

import app.services.agent_service as agent_service
from app.api.schemas import AgentRequest
from tests.fake_store import InMemoryChatStore
from tests.test_api import client, configure_keys  # noqa: F401  (client is a pytest fixture)
from tests.test_streaming import (
    FakeChunk,
    _collect,
    install_fake_langchain,
    install_fake_research,
    parse_events,
    plain_chat,
)

OWNER = "owner-wiring"


def _record_run_configs(monkeypatch) -> list[dict]:
    """Wrap run_config so the test sees the exact trace configuration the production code asks for."""
    recorded: list[dict] = []
    real = agent_service.run_config

    def recording(**kwargs):
        config = real(**kwargs)
        recorded.append(config)
        return config

    monkeypatch.setattr(agent_service, "run_config", recording)
    return recorded


def _check_root_config(config: dict, request_id: str, *, name: str) -> None:
    assert str(config["run_id"]) == request_id, "the API request_id must be the LangSmith root run id"
    assert config["run_name"] == name
    assert config["metadata"]["request_id"] == request_id
    assert "research-agent" in config["tags"]
    blob = repr(config)
    assert OWNER not in blob, "raw owner ids must never be sent to the trace store"
    assert config["metadata"]["user_hash"]


def test_non_streaming_research_request_pins_the_trace_to_the_request_id(monkeypatch, client):  # noqa: F811
    configure_keys(monkeypatch)
    install_fake_research(monkeypatch)
    recorded = _record_run_configs(monkeypatch)

    body = client.post("/api/v1/agent", json={"query": "Hello", "research_mode": "deep"}).json()

    config = next(c for c in recorded if "route:research" in c["tags"])
    assert config["recursion_limit"] == agent_service.GRAPH_RECURSION_LIMIT
    assert str(config["run_id"]) == body["request_id"]
    assert config["run_name"] == "research_agent.request"
    assert config["metadata"]["streaming"] is False


class RecordingChatLLM:
    config = None

    async def astream(self, messages, config=None):
        RecordingChatLLM.config = config
        yield FakeChunk("Hi!")


def _run_stream(monkeypatch, *, research_mode="chat", llm=None):
    store = InMemoryChatStore()
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: store)
    conversation_id = store.ensure_conversation(OWNER, None)
    install_fake_langchain(monkeypatch, llm)
    request = AgentRequest(
        query="Tell me about the topic", conversation_id=UUID(conversation_id), research_mode=research_mode)
    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, OWNER, conversation_id)))
    events = parse_events(frames)
    request_id = next(data["request_id"] for name, data in events if name == "meta")
    return request_id, events


def test_streamed_research_run_is_pinned_and_keeps_the_progress_callback(monkeypatch):
    install_fake_research(monkeypatch)
    recorded = _record_run_configs(monkeypatch)

    request_id, events = _run_stream(monkeypatch, research_mode="deep")
    config = next(c for c in recorded if "route:research" in c["tags"])

    _check_root_config(config, request_id, name="research_agent.request")
    assert "stream" in config["tags"]
    assert callable(config["configurable"]["progress_callback"]), "tracing must not drop the SSE progress hook"
    assert config["recursion_limit"] == agent_service.GRAPH_RECURSION_LIMIT
    assert any(name == "done" for name, _ in events)


def test_streamed_chat_run_is_pinned_to_the_request_id(monkeypatch):
    plain_chat(monkeypatch)

    request_id, events = _run_stream(monkeypatch, llm=RecordingChatLLM())

    _check_root_config(RecordingChatLLM.config, request_id, name="research_agent.chat")
    assert "route:chat" in RecordingChatLLM.config["tags"]
    assert next(data for name, data in events if name == "done")["final_response"] == "Hi!"
