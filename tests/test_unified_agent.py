"""One agent loop: chat, tools and research all go through run_chat_agent; there is no router LLM in the main path."""
import asyncio

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import app.services.agent_service as agent_service
from app.agents import chat_tools
from tests.test_api import client, configure_keys  # noqa: F401  (the `client` fixture)
from tests.test_chat_tools import ScriptedModel, call, run_stream


@pytest.fixture
def unified(monkeypatch):
    for name in ("get_main_graph", "get_stream_router"):
        assert not hasattr(agent_service, name), "the LLM router and the old main graph no longer exist"


def fake_research(captured):
    def _run(**kwargs):
        captured.update(kwargs)
        return {"route": "research", "final_response": "Verified report.", "engine_used": "deep",
                "research_attempts": 1, "review_approved": True,
                "sources": [{"title": "Docs", "url": "https://docs.example.org", "snippet": "d"}]}
    return _run


def test_api_deep_request_is_a_forced_research_call_of_the_main_loop(monkeypatch, client, unified):
    configure_keys(monkeypatch)
    captured = {}
    monkeypatch.setattr(agent_service, "run_research_task", fake_research(captured))
    response = client.post("/api/v1/agent", json={"query": "Compare vector databases", "research_mode": "deep"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["route"] == "research" and body["engine_used"] == "deep" and body["final_response"] == "Verified report."
    assert body["sources"][0]["url"] == "https://docs.example.org" and body["review_approved"] is True
    assert captured["topic"] == "Compare vector databases"


def test_api_chat_request_is_answered_by_the_main_loop_without_a_router(monkeypatch, client, unified):
    configure_keys(monkeypatch)
    seen = {}

    def fake_agent(session, message, config, **kw):
        seen.update(message=message, auto=kw.get("allow_auto_research"), runner=callable(kw.get("research_runner")))
        return chat_tools.ChatAnswer(text="Answer from the loop.", sources=[{"title": "N", "url": "https://n.example/a", "snippet": ""}])

    monkeypatch.setattr(agent_service, "run_chat_agent", fake_agent)
    monkeypatch.setattr(agent_service, "tools_available", lambda s: True)
    response = client.post("/api/v1/agent", json={"query": "Who won the match today?"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["route"] == "chat" and body["final_response"] == "Answer from the loop." and body["engine_used"] is None
    assert seen["runner"] is True and seen["auto"] is False and "Who won the match today?" in seen["message"]


def test_api_chat_without_tools_uses_the_plain_model(monkeypatch, client, unified):
    configure_keys(monkeypatch)
    import app.llm.gemini as gemini

    class Plain:
        def invoke(self, messages):
            return AIMessage(content="plain reply")

    monkeypatch.setattr(gemini, "light_llm", Plain())
    monkeypatch.setattr(agent_service, "tools_available", lambda s: False)
    response = client.post("/api/v1/agent", json={"query": "Explain what a mutex is"})
    assert response.status_code == 200 and response.json()["final_response"] == "plain reply"


def test_stream_model_initiated_research_switches_the_ui_to_research_and_delivers_the_report(monkeypatch, tmp_path):
    """AGENT_AUTO_RESEARCH on: the model calls research_report; the stream gets a late route event and the verified report."""
    monkeypatch.setattr(agent_service, "AGENT_AUTO_RESEARCH", True)
    captured = {}
    monkeypatch.setattr(agent_service, "run_research_task", fake_research(captured))
    real = chat_tools.run_chat_agent

    def agent(session, message, config, **kw):
        model = ScriptedModel([call("research_report", {"task": "Compare X and Y"}), AIMessage(content="rewritten (must not appear)")])
        return real(session, message, config, model=model, **kw)

    events, *_ = run_stream(monkeypatch, tmp_path, "Please do an in-depth sourced comparison of X and Y", None, agent)
    routes = [d["route"] for n, d in events if n == "route"]
    assert routes == ["chat", "research"]
    assert any(n == "activity" and d["id"] == "research-delegation" for n, d in events)
    assert "".join(d["text"] for n, d in events if n == "token") == "Verified report."
    done = next(d for n, d in events if n == "done")
    assert done["route"] == "research" and done["engine_used"] == "deep"


def test_stream_chat_never_delegates_to_research_unless_allowed(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_service, "AGENT_AUTO_RESEARCH", False)
    monkeypatch.setattr(agent_service, "run_research_task", lambda **k: pytest.fail("research must not start unasked"))
    real = chat_tools.run_chat_agent

    def agent(session, message, config, **kw):
        model = ScriptedModel([call("research_report", {"task": "x"}), AIMessage(content="Quick answer.")])
        return real(session, message, config, model=model, **kw)

    events, *_ = run_stream(monkeypatch, tmp_path, "Compare X and Y in depth", None, agent)
    done = next(d for n, d in events if n == "done")
    assert done["route"] == "chat" and done["final_response"] == "Quick answer."


def test_real_research_pipeline_runs_through_the_main_loop_with_progress_and_safety_pass(monkeypatch):
    """No fakes inside research: planner -> search -> writer -> verifier -> reviewer -> output guard, via the loop's tool call."""
    from uuid import uuid4
    from app.api.schemas import AgentRequest
    from tests.scripted_pipeline import ANSWER, install_scripted_pipeline

    install_scripted_pipeline(monkeypatch)
    events = []
    request = AgentRequest(query="What is StateGraph?", research_mode="chat")
    runner = agent_service._research_runner(
        request, "", request_id=uuid4(), owner_id="owner-a", conversation_id=str(uuid4()),
        publish_progress=events.append, streaming=True, slot_claimed=True)
    answer = chat_tools.run_chat_agent(None, "What is StateGraph?", None, research_runner=runner, force_research=True)
    assert answer.research["route"] == "research" and answer.research["engine_used"] == "deep"
    assert answer.text.startswith("StateGraph is the core class") and answer.sources
    assert answer.research["review_approved"] is True                       # the reviewer ran
    assert any(e.get("stage") == "searching" for e in events) and any(e.get("stage") == "review" for e in events)
