"""Deep Agent limits, model routing, coverage and fail-closed behavior (no network)."""
import time
from types import SimpleNamespace

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.agents.research.deep import engine, limits
from app.agents.research.deep.engine import EvidenceCollector, build_tools
from app.agents.research.deep.prompts import build_orchestrator_prompt
from app.agents.research.progress import RunCancelled


class ScriptedModel(GenericFakeChatModel):
    """A chat model that replays a fixed list of AI messages and accepts bind_tools (as create_deep_agent needs)."""

    def bind_tools(self, *args, **kwargs):
        return self


def call(name, args, n):
    return {"name": name, "args": args, "id": f"call-{n}", "type": "tool_call"}


def one_result(query, config=None, activity_id="s", stage="searching", attempt=1, round_number=0):
    return {"query": query, "answer": "", "error": "", "results": [
        {"title": "T", "url": "https://example.com/a", "content": "X is Y in 2024."}]}


def happy_script():
    return iter([
        AIMessage(content="", tool_calls=[
            call("record_research_plan", {"questions": ["What is X today?", "How is X used?"], "report_outline": ["Summary"]}, 1),
            call("task", {"description": "Investigate q1", "subagent_type": "researcher"}, 2)]),
        AIMessage(content="", tool_calls=[call("web_search", {"query": "q1 official docs"}, 3)]),
        AIMessage(content="Finding: X is Y (https://example.com/a)"),
        AIMessage(content="", tool_calls=[call("record_coverage", {"covered": ["q1"], "unanswered": ["q2"], "summary": "q2 thin"}, 4)]),
        AIMessage(content=(
            "# Research report\n\nThe collected evidence supports the first finding [Source 1]. "
            "The second question remains unanswered.\n\n## Sources\n[Source 1] T - https://example.com/a"
        )),
    ])


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    limits.reset_for_tests()
    for name in ("DEEP_TIMEOUT_SECONDS", "DEEP_MAX_TOKENS", "DEEP_MAX_RESEARCHERS", "DEEP_DAILY_LIMIT",
                 "DEEP_LEAD_MODEL", "DEEP_SUBAGENT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(engine, "_run_one_query", one_result)


# ── prompt ───────────────────────────────────────────────────────────────────

def test_lead_prompt_gathers_evidence_and_never_owns_the_final_report():
    prompt = build_orchestrator_prompt(3)
    assert "write_todos" not in prompt, "deepagents >= 0.7 does not ship write_todos by default"
    assert "at most 3 researchers" in prompt
    assert "record_research_plan" in prompt and "record_coverage" in prompt
    assert "GATHER EVIDENCE, not to write the report" in prompt
    assert "Write the complete final report yourself" not in prompt


# ── limits ───────────────────────────────────────────────────────────────────

def test_limit_settings_have_defaults_and_ignore_garbage(monkeypatch):
    assert (limits.timeout_seconds(), limits.max_tokens(), limits.max_researchers(), limits.daily_limit()) == (240, 250_000, 4, 20)
    monkeypatch.setenv("DEEP_MAX_RESEARCHERS", "2")
    monkeypatch.setenv("DEEP_TIMEOUT_SECONDS", "not-a-number")
    assert limits.max_researchers() == 2 and limits.timeout_seconds() == 240


def test_daily_quota_is_per_user_and_resets_each_day(monkeypatch):
    monkeypatch.setenv("DEEP_DAILY_LIMIT", "2")
    assert limits.claim_deep_slot("a") and limits.claim_deep_slot("a")
    assert not limits.claim_deep_slot("a")
    assert limits.claim_deep_slot("b")
    monkeypatch.setattr(limits, "_today", lambda: "2999-01-01")
    assert limits.claim_deep_slot("a"), "a new UTC day starts a new count"


def test_daily_limit_zero_means_unlimited(monkeypatch):
    monkeypatch.setenv("DEEP_DAILY_LIMIT", "0")
    assert all(limits.claim_deep_slot("a") for _ in range(100))


def test_deadline_stops_further_searches(monkeypatch):
    collector = EvidenceCollector({})
    web_search, _, _ = build_tools(collector, None)
    assert "Search 1/" in web_search.invoke({"query": "first"})
    collector.deadline = time.monotonic() - 1
    assert "time budget is used up" in web_search.invoke({"query": "second"})
    assert collector.total_searches == 1


def test_token_budget_stops_further_searches(monkeypatch):
    monkeypatch.setenv("DEEP_MAX_TOKENS", "1000")
    session = SimpleNamespace(report=lambda: {"total_tokens": 5000})
    collector = EvidenceCollector({}, usage_session=session)
    web_search, _, _ = build_tools(collector, None)
    assert "token budget is used up" in web_search.invoke({"query": "anything"})
    assert collector.total_searches == 0


def test_a_failing_usage_meter_never_blocks_research():
    def broken():
        raise RuntimeError("meter down")

    collector = EvidenceCollector({}, usage_session=SimpleNamespace(report=broken))
    web_search, _, _ = build_tools(collector, None)
    assert "Search 1/" in web_search.invoke({"query": "still works"})


# ── the node: end to end with a scripted lead + researcher ───────────────────

def test_full_deep_run_hands_evidence_to_the_writer_and_never_returns_the_leads_report(monkeypatch):
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=happy_script()))
    out = engine.deep_research_node({"research_task": "What is X?"}, None)
    assert out["engine_used"] == "deep_partial"
    assert not str(out.get("draft_report", "")).startswith("# Research report")  # the lead's text is not a report
    assert out["research_plan"]["research_questions"] == ["What is X today?", "How is X used?"]
    assert out["unanswered_questions"] == ["q2"]
    assert out["total_search_count"] == 1 and len(out["search_batches"]) == 1
    assert out["search_batches"][0]["results"][0]["url"] == "https://example.com/a"  # the writer gets the raw evidence


def test_coverage_tool_snapshots_evidence_without_handing_the_lead_a_report_to_write(monkeypatch):
    monkeypatch.setattr(engine, "_run_one_query", one_result)
    collector = EvidenceCollector({})
    web_search, _, record_coverage = build_tools(collector, None)
    web_search.invoke({"query": "official source"})
    result = record_coverage.invoke({"covered": ["What is X?"], "unanswered": [], "summary": "supported"})
    assert result == "Coverage saved."  # the separate writer receives the evidence; the lead never sees a report brief
    assert collector.coverage_recorded is True
    assert collector.coverage_evidence[0]["url"] == "https://example.com/a"
    web_search.invoke({"query": "new independent source"})
    assert collector.coverage_recorded is False  # a new search invalidates the old coverage snapshot


def test_missing_evidence_never_falls_back_to_the_classic_planner(monkeypatch):
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=iter([AIMessage(content="I will not use tools.")])))
    with pytest.raises(RuntimeError, match="did not collect usable source evidence"):
        engine.deep_research_node({"research_task": "What is X?"}, None)


def test_stop_button_unwinds_the_deep_agent(monkeypatch):
    def cancelled(*args, **kwargs):
        raise RunCancelled()

    script = iter([
        AIMessage(content="", tool_calls=[call("task", {"description": "d", "subagent_type": "researcher"}, 1)]),
        AIMessage(content="", tool_calls=[call("web_search", {"query": "q"}, 2)]),
        AIMessage(content="never reached"),
    ])
    monkeypatch.setattr(engine, "_run_one_query", cancelled)
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=script))
    with pytest.raises(RunCancelled):
        engine.deep_research_node({"research_task": "What is X?"}, None)


# ── model routing ────────────────────────────────────────────────────────────

def test_researchers_use_the_cheaper_model_only_when_configured(monkeypatch):
    captured = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    import deepagents

    monkeypatch.setattr(deepagents, "create_deep_agent", fake_create)
    think_arguments = []
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: think_arguments.append(think) or "LEAD")
    collector = EvidenceCollector({})

    monkeypatch.setattr(engine, "deep_subagent_model", lambda: None)
    engine.build_agent(collector, None)
    assert "model" not in captured["subagents"][0] and captured["model"] == "LEAD"
    assert think_arguments == [True]

    monkeypatch.setattr(engine, "deep_subagent_model", lambda: "CHEAP")
    engine.build_agent(collector, None)
    assert captured["subagents"][0]["model"] == "CHEAP"
    assert "write_todos" not in captured["system_prompt"]


# ── which engine a request really gets ───────────────────────────────────────

def _request(mode):
    from app.api.schemas import AgentRequest

    return AgentRequest(query="Compare vector databases", research_mode=mode)


def test_research_always_claims_a_deep_slot_and_never_starts_another_workflow(monkeypatch):
    from fastapi import HTTPException
    import app.services.agent_service as agent_service

    monkeypatch.setattr(agent_service, "deep_engine_available", lambda: True)
    monkeypatch.setenv("DEEP_DAILY_LIMIT", "1")
    assert agent_service._claim_deep_research("u") is None
    with pytest.raises(HTTPException) as limited:
        agent_service._claim_deep_research("u")
    assert limited.value.status_code == 429
    assert "Research was not started" in limited.value.detail

    monkeypatch.setattr(agent_service, "deep_engine_available", lambda: False)
    with pytest.raises(HTTPException) as unavailable:
        agent_service._claim_deep_research("other")
    assert unavailable.value.status_code == 503
    assert "Research was not started" in unavailable.value.detail


# ── the orchestrator forwards the engine choice down and the engine actually used back up ─────

def test_orchestrator_runs_the_deep_pipeline_and_reports_the_engine_used(monkeypatch):
    import app.agents.orchestrator.nodes as nodes

    def fake_invoke(state, config=None):
        return {"draft_report": "Report [Source 1]", "sources": [], "evidence": [], "engine_used": "deep_partial",
                "research_attempts": 1, "review_approved": True}

    monkeypatch.setattr(nodes, "research_graph", SimpleNamespace(invoke=fake_invoke))
    out = nodes.research_subagent_node({"topic": "q", "research_query": "q"}, None)
    assert out["engine_used"] == "deep_partial"

    monkeypatch.setattr(nodes, "research_graph", SimpleNamespace(invoke=lambda s, config=None: {"draft_report": "r"}))
    assert nodes.research_subagent_node({"topic": "q"}, None)["engine_used"] == "deep"


# ── hybrid mode (default): the deep agent gathers evidence, the verified writer chain produces the report ──────────

def test_report_mode_is_not_configurable(monkeypatch):
    """There is no env value that lets the lead agent publish an unverified report."""
    monkeypatch.setenv("DEEP_REPORT_MODE", "autonomous")
    assert not hasattr(limits, "report_mode") and not hasattr(limits, "hybrid_report")
    assert "GATHER EVIDENCE" in build_orchestrator_prompt(3)


def test_hybrid_prompt_gathers_evidence_and_does_not_write_the_report():
    prompt = build_orchestrator_prompt(3)
    assert "GATHER EVIDENCE, not to write the report" in prompt
    assert "Do NOT write the report" in prompt and "at most 3 researchers" in prompt
    assert "Write the complete final report yourself" not in prompt


def test_hybrid_run_hands_evidence_to_the_writer_instead_of_a_lead_report(monkeypatch):
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=happy_script()))
    out = engine.deep_research_node({"research_task": "What is X?"}, None)
    assert "draft_report" not in out and "sources" not in out          # the writer builds them from the evidence
    assert out["engine_used"] == "deep_partial"   # q2 was left unanswered
    assert out["unanswered_questions"] == ["q2"]
    assert out["total_search_count"] == 1 and out["search_batches"][0]["results"][0]["url"] == "https://example.com/a"


def test_hybrid_coverage_tool_does_not_dump_evidence_back_to_the_lead():
    collector = EvidenceCollector({})
    web_search, _, record_coverage = build_tools(collector, None)
    web_search.invoke({"query": "official source"})
    assert record_coverage.invoke({"covered": ["What is X?"], "unanswered": [], "summary": "ok"}) == "Coverage saved."
    assert collector.coverage_recorded is True


def test_hybrid_forgotten_coverage_call_is_not_flagged_incomplete(monkeypatch):
    script = iter([
        AIMessage(content="", tool_calls=[
            call("record_research_plan", {"questions": ["What is X?"], "report_outline": ["Summary"]}, 1),
            call("task", {"description": "Research X", "subagent_type": "researcher"}, 2),
        ]),
        AIMessage(content="", tool_calls=[call("web_search", {"query": "X official"}, 3)]),
        AIMessage(content="X is supported by the collected source (https://example.com/a)."),
        AIMessage(content="Done."),
    ])
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=script))
    out = engine.deep_research_node({"research_task": "What is X?"}, None)
    assert out["engine_used"] == "deep" and out["unanswered_questions"] == [] and not out["research_stop_reason"]


def test_hybrid_crash_after_evidence_keeps_the_work_as_a_visible_partial_result(monkeypatch):
    def script():
        yield AIMessage(content="", tool_calls=[
            call("record_research_plan", {"questions": ["What is X today?", "How is X used?"], "report_outline": ["S"]}, 1),
            call("task", {"description": "d", "subagent_type": "researcher"}, 2)])
        yield AIMessage(content="", tool_calls=[call("web_search", {"query": "q"}, 3)])
        raise RuntimeError("model API died")

    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=script()))
    out = engine.deep_research_node({"research_task": "What is X?"}, None)
    assert out["engine_used"] == "deep_partial" and out["research_stop_reason"] == "error"
    assert out["unanswered_questions"] == ["What is X today?", "How is X used?"]
    assert out["search_batches"]


def test_hybrid_crash_with_no_evidence_still_fails_loudly_and_keeps_the_cause(monkeypatch):
    def script():
        yield AIMessage(content="", tool_calls=[call("task", {"description": "d", "subagent_type": "researcher"}, 1)])
        raise RuntimeError("503 UNAVAILABLE high demand")

    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=script()))
    with pytest.raises(RuntimeError, match="no other workflow to fall back to") as info:
        engine.deep_research_node({"research_task": "What is X?"}, None)
    assert "503" in str(info.value.__cause__)                            # the error handler can still say "overloaded"


def test_graph_always_routes_deep_evidence_through_the_writer_chain(monkeypatch):
    from app.agents.research import graph
    monkeypatch.setenv("DEEP_REPORT_MODE", "autonomous")  # a leftover variable must change nothing
    edges = {(e.source, e.target) for e in graph.research_graph.get_graph().edges}
    assert ("deep_research_agent", "research_report_writer_agent") in edges
    assert ("deep_research_agent", "__end__") not in edges


# ── end to end through the real compiled graph (scripted models, no network) ─────────────────────────────────────

def _graph_run(monkeypatch):
    from tests.scripted_pipeline import ANSWER, EVIDENCE_TEXT, EVIDENCE_URL, install_scripted_pipeline
    from app.agents.research import graph
    install_scripted_pipeline(monkeypatch)
    monkeypatch.setattr(graph, "deep_engine_available", lambda: True)
    monkeypatch.setattr(engine, "_run_one_query", lambda query, *a, **k: {"query": query, "answer": "", "error": "", "results": [
        {"title": "LangGraph docs", "url": EVIDENCE_URL, "content": EVIDENCE_TEXT}]})
    script = iter([
        AIMessage(content="", tool_calls=[
            call("record_research_plan", {"questions": ["What is StateGraph?"], "report_outline": ["Summary"]}, 1),
            call("task", {"description": "Investigate", "subagent_type": "researcher"}, 2)]),
        AIMessage(content="", tool_calls=[call("web_search", {"query": "StateGraph docs"}, 3)]),
        AIMessage(content=f"Finding: StateGraph is the core class ({EVIDENCE_URL})"),
        AIMessage(content="", tool_calls=[call("record_coverage", {"covered": ["What is StateGraph?"], "unanswered": [], "summary": "ok"}, 4)]),
        AIMessage(content="# Lead report\n\nWritten by the lead agent itself [Source 1]."),
    ])
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=script))
    return graph.research_graph.invoke(
        {"messages": [], "research_task": "What is StateGraph?"}, config={"recursion_limit": 60}), ANSWER


def test_hybrid_graph_runs_deep_agent_then_writer_verifier_and_reviewer(monkeypatch):
    result, answer = _graph_run(monkeypatch)
    assert result["draft_report"].startswith("StateGraph is the core class")          # the writer's report, not the lead's
    assert "Lead report" not in result["draft_report"]
    assert result["review_approved"] is True                                          # the reviewer ran
    assert result["engine_used"] == "deep" and result["sources"] and result["evidence"]


def test_deep_report_mode_env_cannot_bypass_the_verified_chain(monkeypatch):
    monkeypatch.setenv("DEEP_REPORT_MODE", "autonomous")
    result, _ = _graph_run(monkeypatch)
    assert result["draft_report"].startswith("StateGraph is the core class")  # the writer's report, not the lead's
    assert "Lead report" not in result["draft_report"]
    assert result["review_approved"] is True                                  # the reviewer still ran