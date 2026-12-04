from langgraph.graph import END, START, StateGraph
from langchain_core.runnables import RunnableConfig

from app.agents.research.deep.engine import deep_engine_available, deep_research_node
from app.agents.research.nodes import initialize_research_node, prepare_revision_node, prepare_rewrite_node
from app.agents.research.progress import emit_activity
from app.agents.research.routing import route_after_reviewer
from app.agents.research.state import ResearchState
from app.llm.usage import usage_step, record_rewrite
from app.agents.research.verification import verify_report
from app.agents.research.subagents import (
    research_report_writer_agent,
    research_reviewer_agent,
)


def _attempt(state: ResearchState) -> int:
    return int(state.get("research_attempts", 0) or 0) + 1


def _tracked_writer(state: ResearchState, config: RunnableConfig | None = None):
    attempt = _attempt(state)
    activity_id = f"synthesis-{attempt}"
    emit_activity(
        config,
        activity_id=activity_id,
        stage="synthesis",
        title="Report Writer · Synthesizing findings",
        detail="Synthesizing collected evidence into a source-backed report.",
        status="started",
        attempt=attempt,
    )
    if int(state.get("research_attempts", 0) or 0) >= 1:
        record_rewrite()
    with usage_step("writer"):
        result = research_report_writer_agent.invoke(state, config=config)
    report = str(result.get("draft_report", "") or "")
    sources = result.get("sources", []) or []
    emit_activity(
        config,
        activity_id=activity_id,
        stage="synthesis",
        title="Research report draft ready",
        detail=f"Drafted {len(report.split())} words using {len(sources)} collected source links.",
        status="completed",
        source_count=len(sources),
        word_count=len(report.split()),
        attempt=attempt,
    )
    return result


def _tracked_verifier(state: ResearchState, config: RunnableConfig | None = None):
    attempt = int(state.get("research_attempts", 0) or 0)
    activity_id = f"verify-{attempt}"
    evidence = state.get("evidence", []) or []
    emit_activity(
        config,
        activity_id=activity_id,
        stage="verification",
        title="Claim Verifier · Checking figures against sources",
        detail="Matching every cited number, percentage and year in the draft against the text of the source it cites.",
        status="started",
        attempt=attempt,
        source_count=len(evidence),
    )
    checks = verify_report(str(state.get("draft_report", "") or ""), evidence)
    blocking = int(checks.get("blocking_count", 0))
    emit_activity(
        config,
        activity_id=activity_id,
        stage="verification",
        title="Claim Verifier · All figures matched" if not blocking else "Claim Verifier · Found unsupported figures",
        detail=str(checks.get("summary", ""))[:600],
        status="completed" if not blocking else "rejected",
        attempt=attempt,
        checked_figures=int(checks.get("checked_figures", 0)),
        flagged_count=blocking,
    )
    return {"claim_checks": checks}


def _tracked_reviewer(state: ResearchState, config: RunnableConfig | None = None):
    attempt = int(state.get("research_attempts", 0) or 0)
    activity_id = f"review-{attempt}"
    emit_activity(
        config,
        activity_id=activity_id,
        stage="review",
        title="Research Reviewer · Checking the draft",
        detail="Checking the report against the task, research questions, evidence coverage and sources.",
        status="started",
        attempt=attempt,
        source_count=len(state.get("sources", []) or []),
    )
    with usage_step("reviewer"):
        result = research_reviewer_agent.invoke(state, config=config)
    approved = bool(result.get("review_approved", False))
    summary = str(result.get("review_summary", "") or ("The report was approved." if approved else "The report needs revision."))
    emit_activity(
        config,
        activity_id=activity_id,
        stage="review",
        title="Research Reviewer · Approved the report" if approved else "Reviewer requested improvements",
        detail=summary[:600],
        status="completed" if approved else "rejected",
        attempt=attempt,
        source_count=len(result.get("sources", state.get("sources", [])) or []),
    )
    return result


"""Deep Research pipeline (the only research workflow):

    initialize -> deep_research_agent (lead agent -> parallel researchers -> evidence ledger)
               -> research_report_writer_agent -> claim_verifier -> research_reviewer_agent
               -> end | prepare_rewrite (writer again, same evidence) | prepare_revision (deep agent again)

The lead agent never writes the report; every report goes through the writer, claim verifier and reviewer.
"""
builder = StateGraph(ResearchState)
builder.add_node("initialize", initialize_research_node)
builder.add_node("deep_research_agent", deep_research_node)
builder.add_node("research_report_writer_agent", _tracked_writer)
builder.add_node("claim_verifier", _tracked_verifier)
builder.add_node("research_reviewer_agent", _tracked_reviewer)
builder.add_node("prepare_revision", prepare_revision_node)
builder.add_node("prepare_rewrite", prepare_rewrite_node)

builder.add_edge(START, "initialize")


def _research_entry(state: ResearchState) -> str:
    """Research always runs on the Deep Agent; if it cannot run, fail loudly (there is no other workflow to fall back to)."""
    if not deep_engine_available():
        raise RuntimeError(
            "Deep Research is unavailable: the Deep Agents engine is disabled (DEEP_RESEARCH_ENABLED=false) or the "
            "`deepagents` package is not installed. Research did not start."
        )
    return "deep_research_agent"


_ENTRY_TARGETS = {"deep_research_agent": "deep_research_agent"}
builder.add_conditional_edges("initialize", _research_entry, _ENTRY_TARGETS)
builder.add_edge("research_report_writer_agent", "claim_verifier")
builder.add_edge("claim_verifier", "research_reviewer_agent")
builder.add_conditional_edges(
    "research_reviewer_agent",
    route_after_reviewer,
    {"end": END, "rewrite": "prepare_rewrite", "prepare_revision": "prepare_revision"},
)
builder.add_edge("prepare_rewrite", "research_report_writer_agent")
builder.add_conditional_edges("prepare_revision", _research_entry, _ENTRY_TARGETS)


builder.add_edge("deep_research_agent", "research_report_writer_agent")

research_graph = builder.compile()
