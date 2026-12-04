"""Research always runs on the Deep Agent; the request field only chooses chat vs the Deep Research switch."""
import pytest
from pydantic import ValidationError

from app.api.schemas import AgentRequest


def test_default_is_chat():
    request = AgentRequest(query="What is LangGraph?")
    assert request.research_mode == "chat" and request.think is False


def test_legacy_standard_value_means_chat():
    assert AgentRequest(query="hi", research_mode="standard").research_mode == "chat"


def test_deep_is_accepted_and_automatically_enables_thinking():
    request = AgentRequest(query="Compare vector databases", research_mode="deep", think=False)
    assert request.research_mode == "deep" and request.think is True
    with pytest.raises(ValidationError):
        AgentRequest(query="hello", research_mode="turbo")


def test_entry_is_always_the_deep_agent_and_fails_loudly_when_unavailable(monkeypatch):
    from app.agents.research import graph

    monkeypatch.setattr(graph, "deep_engine_available", lambda: True)
    assert graph._research_entry({}) == "deep_research_agent"

    monkeypatch.setattr(graph, "deep_engine_available", lambda: False)
    with pytest.raises(RuntimeError, match="Research did not start"):
        graph._research_entry({})
