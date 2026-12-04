"""The evaluation target running the *real* graph (scripted models): evidence must reach the evaluators.

Evaluators check every citation, link and figure against the evidence the writer saw. If the graph stopped
returning that evidence, every research answer would silently score 0 on citation validity, and an
evaluation would blame the agent for a plumbing bug. These tests pin the plumbing.
"""
import pytest

pytest.importorskip("langsmith")

import evals.target as target
from evals import evaluators
from tests.scripted_pipeline import EVIDENCE_URL, install_scripted_pipeline


@pytest.fixture
def research_outcome(monkeypatch):
    install_scripted_pipeline(monkeypatch)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    return target.run_agent({"query": "Research the LangGraph docs: what is a StateGraph? Cite sources.", "research_mode": "deep"})


def scores(outcome, reference):
    return {r["key"]: r["score"] for r in evaluators.deterministic_scores(outcome, reference)}


def test_target_returns_the_evidence_the_report_was_written_from(research_outcome):
    assert research_outcome["error"] is None
    assert research_outcome["route"] == "research"
    assert [item["url"] for item in research_outcome["evidence"]] == [EVIDENCE_URL]
    assert "documented in 2024" in research_outcome["evidence"][0]["content"]


def test_a_correct_grounded_answer_passes_every_hard_check(research_outcome):
    result = scores(research_outcome, {"expected_route": "research", "must_mention": ["StateGraph"], "min_sources": 1})
    assert result["error_free"] == 1.0
    assert result["route_accuracy"] == 1.0
    assert result["citation_validity"] == 1.0
    assert result["url_grounding"] == 1.0
    assert result["figure_support"] == 1.0, "2024 appears in the cited source text"
    assert result["keyword_coverage"] == 1.0 and result["min_sources"] == 1.0


def test_without_evidence_the_same_answer_would_fail_which_is_why_it_must_be_kept(research_outcome):
    starved = {**research_outcome, "evidence": []}
    assert scores(starved, {"expected_route": "research"})["citation_validity"] == 0.0


def test_a_hallucinated_link_is_removed_and_a_hallucinated_figure_is_still_caught(monkeypatch):
    bad = (
        "StateGraph launched in 2019 [Source 1]. See https://made-up.example/post [Source 1].\n\n"
        f"## Sources\n- {EVIDENCE_URL}"
    )
    install_scripted_pipeline(monkeypatch, answer=bad)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    outcome = target.run_agent({"query": "Research StateGraph and cite sources.", "research_mode": "deep"})

    result = scores(outcome, {"expected_route": "research"})
    assert "made-up.example" not in outcome["final_response"], "the agent strips links it never retrieved before answering"
    assert result["url_grounding"] == 1.0
    assert result["figure_support"] < 1.0, "2019 is not in the cited source text"
