"""Step 5: incomplete deep research must be disclosed in the final answer, in code, not by model goodwill."""
from types import SimpleNamespace

from app.agents.orchestrator.nodes import finalize_node
from app.agents.research.completeness import build_incomplete_notice
from app.agents.research.deep import engine
from app.agents.research.deep.engine import EvidenceCollector, build_tools
from tests.test_deep_hardening import ScriptedModel, AIMessage, call


def test_complete_deep_run_has_no_notice():
    assert build_incomplete_notice("deep", [], "") == ""


def test_standard_engine_is_never_touched():
    assert build_incomplete_notice("standard", ["x"], "") == ""
    assert build_incomplete_notice("standard_fallback", ["x"], "error") == ""


def test_partial_run_lists_the_questions_not_researched():
    notice = build_incomplete_notice("deep_partial", ["q1", "q2"], "error")
    assert "incomplete" in notice and "not researched" in notice
    assert "- q1" in notice and "- q2" in notice and "error" in notice


def test_unanswered_questions_trigger_notice_even_on_a_clean_deep_run():
    assert "- India salary data" in build_incomplete_notice("deep", ["India salary data"], "")


def test_long_lists_are_capped():
    notice = build_incomplete_notice("deep", [f"q{i}" for i in range(12)], "")
    assert "- q7" in notice and "- q8" not in notice and "4 more" in notice


REPORT = "LangGraph is a library for stateful agents [Source 1].\n\n- [Source 1] Docs (https://langchain-ai.github.io/langgraph/)"
SOURCES = [{"title": "Docs", "url": "https://langchain-ai.github.io/langgraph/", "snippet": ""}]


def test_notice_is_appended_even_when_the_reviewer_approved():
    out = finalize_node({"draft_report": REPORT, "sources": SOURCES, "review_approved": True, "engine_used": "deep_partial",
                         "unanswered_questions": ["q1"], "research_stop_reason": "error"})["final_response"]
    assert out.startswith(REPORT) and "Research completeness warning" in out and "- q1" in out


def test_finalize_unchanged_for_complete_research():
    out = finalize_node({"draft_report": REPORT, "sources": SOURCES, "review_approved": True, "engine_used": "deep"})["final_response"]
    assert out == REPORT


def test_time_limit_is_recorded_as_stop_reason(monkeypatch):
    monkeypatch.setattr(engine.time, "monotonic", lambda: 10**9)
    collector = EvidenceCollector({})
    collector.deadline = 0
    web_search, _, _ = build_tools(collector, None)
    web_search.invoke({"query": "anything"})
    assert collector.stop_reason == "time"


def test_crash_before_coverage_marks_every_planned_question_unanswered(monkeypatch):
    def script():
        yield AIMessage(content="", tool_calls=[call("record_research_plan", {"questions": ["What is X today?", "How is X used?"], "report_outline": ["Summary"]}, 1)])
        yield AIMessage(content="", tool_calls=[call("task", {"description": "d", "subagent_type": "researcher"}, 2)])
        yield AIMessage(content="", tool_calls=[call("web_search", {"query": "q"}, 3)])
        raise RuntimeError("model API died")

    from tests.test_deep_hardening import one_result
    monkeypatch.setattr(engine, "_run_one_query", one_result)
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=script()))
    out = engine.deep_research_node({"research_task": "What is X?"}, None)
    assert out["engine_used"] == "deep_partial" and out["research_stop_reason"] == "error"
    assert out["unanswered_questions"] == ["What is X today?", "How is X used?"]
