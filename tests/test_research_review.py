from types import SimpleNamespace

import pytest

pytest.importorskip("langchain_core")

from app.agents.research.nodes import initialize_research_node, prepare_revision_node


def test_initialization_captures_original_research_task():
    human_message = SimpleNamespace(type="human", content="Research LangGraph")
    state = {"messages": [human_message], "search_count": 2}
    update = initialize_research_node(state)
    assert update["research_task"] == "Research LangGraph"
    assert update["search_count"] == 0
    assert update["research_attempts"] == 0


def test_revision_prompt_contains_previous_report_feedback_and_resets_search_budget():
    state = {
        "research_task": "Research LangGraph",
        "draft_report": "Previous report",
        "review_feedback": "Add official sources and explain StateGraph clearly.",
        "search_count": 3,
    }
    update = prepare_revision_node(state)
    assert update["search_count"] == 0
    prompt = update["messages"][0].content
    assert "Research LangGraph" in prompt
    assert "Previous report" in prompt
    assert "Add official sources" in prompt


def test_reviewer_node_returns_approval_and_feedback(monkeypatch):
    import app.agents.research.reviewer as reviewer

    class FakeReviewerLLM:
        def invoke(self, messages):
            return reviewer.ResearchReviewDecision(
                approved=False,
                feedback="Add an official source and clarify the timeline.",
                summary="The report is missing key evidence.",
            )

    monkeypatch.setattr(reviewer, "reviewer_llm", FakeReviewerLLM())
    result = reviewer.research_reviewer_node({
        "research_task": "Explain LangGraph",
        "draft_report": "A short report.",
        "research_attempts": 1,
        "sources": [],
    })

    assert result["review_approved"] is False
    assert "official source" in result["review_feedback"]
    assert "missing key evidence" in result["review_summary"]
