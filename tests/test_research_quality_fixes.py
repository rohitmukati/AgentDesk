import os
from types import SimpleNamespace

import pytest

pytest.importorskip("langchain_core")
pytest.importorskip("langchain_google_genai")
pytest.importorskip("langchain_tavily")
os.environ.setdefault("GOOGLE_API_KEY", "test-google-key")
os.environ.setdefault("TAVILY_API_KEY", "test-tavily-key")

from langchain_core.messages import AIMessage, HumanMessage


def _run_writer(monkeypatch, state):
    import app.agents.research.nodes as nodes

    calls = []

    def fake_invoke(messages):
        calls.append(messages)
        return AIMessage(content="## Report\nRewritten.")

    monkeypatch.setattr(nodes, "llm", SimpleNamespace(invoke=fake_invoke))
    nodes.final_research_report_node(state)
    return calls[0][1].content  # the HumanMessage sent to the writer


def test_rewrite_prompt_contains_previous_draft_and_problems(monkeypatch):
    state = {
        "messages": [HumanMessage(content="Explain agents")],
        "research_attempts": 1,
        "review_feedback": "A statistic is mis-cited.",
        "draft_report": "## Old draft\nFull earlier text with detail.",
    }
    prompt = _run_writer(monkeypatch, state)
    assert "A statistic is mis-cited." in prompt
    assert "Full earlier text with detail." in prompt
    assert "Do not shorten" in prompt


def test_first_draft_prompt_has_no_previous_draft_block(monkeypatch):
    state = {"messages": [HumanMessage(content="Explain agents")], "draft_report": "stale text"}
    prompt = _run_writer(monkeypatch, state)
    assert "Previous draft" not in prompt
    assert "stale text" not in prompt


def test_gap_and_reviewer_use_their_own_tiers(monkeypatch):
    import app.llm.gemini as gemini
    from app.core.request_keys import ProviderKeys, set_request_keys

    names = ["main", "light", "gap", "reviewer", "think"]
    monkeypatch.setattr(gemini, "_build_models", lambda g, q: tuple(names))
    set_request_keys(ProviderKeys(google="k"))
    try:
        assert gemini._resolve(0) == "main"
        assert gemini._resolve(1) == "light"
        assert gemini._resolve(2) == "gap"
        assert gemini._resolve(3) == "reviewer"
        assert gemini._resolve(4) == "think"
    finally:
        set_request_keys(None)


def test_extra_tiers_fall_back_when_builder_returns_two_models(monkeypatch):
    import app.llm.gemini as gemini
    from app.core.request_keys import ProviderKeys, set_request_keys

    monkeypatch.setattr(gemini, "_build_models", lambda g, q: ("main", "light"))
    set_request_keys(ProviderKeys(google="k"))
    try:
        assert gemini._resolve(2) == "light"   # gap analyst -> light model
        assert gemini._resolve(3) == "main"    # reviewer -> main model
        assert gemini._resolve(4) == "main"    # extended thinking -> main model on legacy builders
    finally:
        set_request_keys(None)


def test_gap_analyst_defaults_to_higher_effort_than_router():
    import app.llm.gemini as gemini

    assert gemini.GEMINI_GAP_REASONING_EFFORT == "medium"
    assert gemini.GEMINI_LIGHT_REASONING_EFFORT == "low"
