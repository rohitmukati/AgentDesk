import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langchain_core")

from app.agents.research.graph import research_graph
from app.agents.research.subagents import (
    research_report_writer_agent,
    research_reviewer_agent,
)


def test_research_graph_is_the_deep_agent_pipeline_and_nothing_else():
    node_names = set(research_graph.get_graph().nodes)

    # lead agent + parallel researchers (one node), then the hybrid writer -> claim verifier -> reviewer chain
    assert "deep_research_agent" in node_names
    assert "research_report_writer_agent" in node_names
    assert "claim_verifier" in node_names
    assert "research_reviewer_agent" in node_names
    # the classic standard workflow is gone
    for removed in (
        "research_planner_agent", "evidence_search_worker", "research_gap_analyst_agent",
        "targeted_follow_up_search_worker", "connector_worker",
    ):
        assert removed not in node_names


def test_writer_and_reviewer_are_compiled_child_graphs_inside_the_research_agent():
    assert callable(research_report_writer_agent.invoke)
    assert callable(research_reviewer_agent.invoke)
    assert "review_report" in set(research_reviewer_agent.get_graph().nodes)


def test_there_is_no_router_graph_any_more():
    """One agent loop only: the old router/main_graph must not come back as a second architecture."""
    import importlib.util

    assert importlib.util.find_spec("app.agents.orchestrator.graph") is None
    assert importlib.util.find_spec("app.agents.orchestrator.routing") is None
