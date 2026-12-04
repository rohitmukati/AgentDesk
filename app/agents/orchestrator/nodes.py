import logging

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from app.llm.usage import (
    current_session,
    log_run_summary,
    log_session_summary,
    snapshot as usage_snapshot,
)
from app.agents.state import AgentState
from app.agents.research.completeness import build_incomplete_notice
from app.agents.research.graph import research_graph
from app.agents.research.sources import collect_public_sources, merge_public_sources, strip_ungrounded_urls
from app.agents.research.progress import emit_activity

from app.agents.guardrails_config import  output_guard
from guardrails.errors import ValidationError

logger = logging.getLogger("research_agent.orchestrator")


def content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts = []
        for item in content:
            if isinstance(item, dict) and "text" in item:
                text_parts.append(item["text"])
            elif isinstance(item, str):
                text_parts.append(item)
        return "\n".join(text_parts)
    return str(content) if content is not None else ""


def research_subagent_node(state: AgentState, config: RunnableConfig | None = None):
    attempt = int(state.get("research_attempts", 0) or 0) + 1
    # Research always runs on the Deep Agent; the writer, claim verifier and reviewer always produce the report.
    emit_activity(
        config,
        activity_id=f"research-workflow-{attempt}",
        stage="planning",
        title="Deep Research · Starting the Deep Agent pipeline",
        detail="A lead agent plans, parallel researchers gather evidence, then the writer, claim verifier and reviewer produce the report.",
        status="started",
        attempt=attempt,
    )
    research_task = (
        f"Original user query:\n{state['topic']}\n\n"
        f"Relevant conversation context:\n{state.get('conversation_context', '') or 'No prior conversation context.'}\n\n"
        f"Assigned research task:\n{state.get('research_query', state['topic'])}\n\n"
        "Perform deep research, not a single broad web search. Plan the research questions, delegate "
        "them to parallel researchers, inspect evidence coverage and run targeted follow-up searches "
        "for important gaps. Your job is to gather source-backed evidence; a separate writer, claim "
        "verifier and reviewer turn it into the report and may request evidence-driven revisions "
        "before the final result is returned."
    )

    outer_configurable = (config or {}).get("configurable") or {}
    progress_callback = outer_configurable.get("progress_callback")
    inner_config = {"recursion_limit": 60, "run_name": "research_workflow", "tags": ["research-workflow", "deep-agent", "hybrid"]}
    if callable(progress_callback):
        inner_config["configurable"] = {"progress_callback": progress_callback}
    usage_session = current_session()
    usage_checkpoint = usage_session.checkpoint() if usage_session is not None else None
    usage_before = usage_snapshot() if usage_session is None else None
    result = research_graph.invoke(
        {"messages": [HumanMessage(content=research_task)]},
        config=inner_config,
    )
    if usage_session is not None and usage_checkpoint is not None:
        log_session_summary("Research subgraph", usage_session, usage_checkpoint)
    elif usage_before is not None:
        log_run_summary("Research subgraph (process-wide fallback)", usage_before)

    report = result.get("draft_report", "").strip()
    if not report:
        messages = result.get("messages", [])
        report = content_to_text(messages[-1].content) if messages else ""

    sources = merge_public_sources(
        state.get("sources", []),
        result.get("sources", []),
        collect_public_sources(result.get("messages", [])),
    )
    engine_used = result.get("engine_used") or "deep"
    emit_activity(
        config,
        activity_id=f"research-workflow-{attempt}",
        stage="review",
        title="Deep Research · Pipeline complete",
        detail=(
            f"Finished after {int(result.get('research_attempts', attempt) or attempt)} research attempt(s). "
            + ("The reviewer approved the report." if result.get("review_approved") else "Returning the report with any remaining review issues.")
        ),
        status="completed",
        attempt=int(result.get("research_attempts", attempt) or attempt),
        source_count=len(sources),
    )

    logger.info(
        "research_run engine=%s attempts=%s sources=%s evidence=%s legacy_review=%s",
        engine_used,
        result.get("research_attempts", 0),
        len(sources),
        len(result.get("evidence", []) or []),
        bool(result.get("review_approved")),
    )
    return {
        "draft_report": report,
        "research_attempts": result.get("research_attempts", 0),
        "review_approved": result.get("review_approved", False),
        "review_feedback": result.get("review_feedback", ""),
        "review_summary": result.get("review_summary", ""),
        "sources": sources,
        "evidence": result.get("evidence", []) or [],
        "engine_used": engine_used,
        "unanswered_questions": result.get("unanswered_questions", []) or [],
        "research_stop_reason": result.get("research_stop_reason", "") or "",
    }

def build_incomplete_notice_block(state: AgentState) -> str:
    notice = build_incomplete_notice(state.get("engine_used"), state.get("unanswered_questions"), state.get("research_stop_reason"))
    return f"\n\n---\n\n{notice}" if notice else ""


def finalize_node(state: AgentState):
    report = state.get("draft_report", "").strip()

    # ── OUTPUT GUARD — har report pe chalta hai ──────────────────
    try:
        output_guard.validate(report)
    except ValidationError:
        return {
            "final_response": "The research could not produce a valid response. Please try again with a more specific query."
        }
    # ─────────────────────────────────────────────────────────────

    # A report may only link to pages the research actually retrieved. This stops a link supplied in the
    # request (or recalled from memory) from being presented to the reader as if it were verified.
    if report:
        allowed = [item.get("url", "") for item in (state.get("sources") or []) + (state.get("evidence") or []) if isinstance(item, dict)]
        report, removed = strip_ungrounded_urls(report, allowed)
        if removed:
            logger.warning("Removed %d unverified link(s) from the report: %s", len(removed), removed[:5])

    # Incomplete deep research is always disclosed, even when the reviewer approved the draft.
    if report:
        report += build_incomplete_notice_block(state)

    if state.get("review_approved", False) or not report:
        return {"final_response": report}

    summary = (state.get("review_summary") or "Some evidence gaps may remain.").strip()
    feedback = (state.get("review_feedback") or "The available evidence did not resolve every review concern.").strip()
    notes = ["### Research note", "The report was reviewed, but some limitations remain after the available revision attempts."]
    if summary:
        notes.append(f"**Main limitation:** {summary}")
    if feedback and feedback != summary:
        notes.append(f"**Additional context:** {feedback}")
    return {"final_response": f"{report}\n\n---\n\n" + "\n\n".join(notes)}