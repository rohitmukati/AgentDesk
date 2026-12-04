import os

import pytest

pytest.importorskip("langchain_core")
pytest.importorskip("langchain_google_genai")
pytest.importorskip("langchain_tavily")
os.environ.setdefault("GOOGLE_API_KEY", "test-google-key")
os.environ.setdefault("TAVILY_API_KEY", "test-tavily-key")

import app.core.config as config

config.GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
config.TAVILY_API_KEY = os.environ["TAVILY_API_KEY"]

import json

from langchain_core.messages import HumanMessage, ToolMessage

from app.agents.research.nodes import (
    _collect_search_evidence,
    _format_evidence,
    _get_research_task,
)


def test_extracts_tavily_results_and_deduplicates_urls():
    payload = {
        "query": "StateGraph documentation",
        "results": [
            {"title": "StateGraph API", "url": "https://example.com/stategraph", "content": "A graph over shared state."},
            {"title": "StateGraph API duplicate", "url": "https://example.com/stategraph", "content": "Duplicate."},
        ],
    }
    messages = [
        HumanMessage(content="Explain StateGraph"),
        ToolMessage(content=json.dumps(payload), tool_call_id="call_1"),
    ]
    sources = _collect_search_evidence(messages)
    assert len(sources) == 1
    assert sources[0]["title"] == "StateGraph API"
    assert sources[0]["url"] == "https://example.com/stategraph"
    assert "shared state" in sources[0]["content"]


def test_extracts_user_task_as_text():
    messages = [HumanMessage(content="Explain StateGraph")]
    assert _get_research_task(messages) == "Explain StateGraph"


def test_evidence_prompt_includes_source_url_and_content():
    formatted = _format_evidence([{
        "title": "StateGraph API",
        "url": "https://example.com/stategraph",
        "content": "A graph over shared state.",
    }])
    assert "StateGraph API" in formatted
    assert "https://example.com/stategraph" in formatted
    assert "A graph over shared state." in formatted


def test_final_synthesis_retries_once_after_empty_response(monkeypatch):
    from langchain_core.messages import AIMessage
    import app.agents.research.nodes as nodes

    responses = iter([
        AIMessage(content=[]),
        AIMessage(content="## Summary\nStateGraph is a shared-state graph.")
    ])
    calls = []

    def fake_invoke(messages):
        calls.append(messages)
        return next(responses)

    from types import SimpleNamespace
    monkeypatch.setattr(nodes, "llm", SimpleNamespace(invoke=fake_invoke))
    state = {
        "messages": [HumanMessage(content="Explain StateGraph")]
    }
    result = nodes.final_research_report_node(state)
    assert len(calls) == 2
    assert "StateGraph is a shared-state graph" in result["messages"][0].content
