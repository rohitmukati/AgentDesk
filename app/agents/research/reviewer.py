from pydantic import BaseModel, Field
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from app.agents.research.prompts import RESEARCH_REVIEW_SYSTEM_PROMPT
from app.agents.research.progress import emit_activity
from app.agents.research.routing import MAX_RESEARCH_ATTEMPTS
from app.agents.research.sources import source_quality
from app.agents.research.verification import (
    MIN_BLOCKING_CLAIMS_TO_REJECT,
    verification_feedback,
    verification_note,
)
from app.llm.gemini import review_llm


class ResearchReviewDecision(BaseModel):
    approved: bool = Field(description="Whether the report meets the task requirements")
    feedback: str = Field(description="Specific, actionable improvements if the report is rejected")
    summary: str = Field(description="A brief explanation of the review decision")
    needs_more_evidence: bool = Field(
        default=True,
        description=(
            "True only if fixing the report needs new web searches (uncovered questions, thin or weak evidence). "
            "False if it can be fixed by rewriting from the evidence already collected."
        ),
    )


reviewer_llm = review_llm.with_structured_output(
    ResearchReviewDecision,
    method="json_schema",
)


def research_reviewer_node(state, config: RunnableConfig | None = None):
    task = state.get("research_task", "Not provided")
    attempt = int(state.get("research_attempts", 0) or 0)
    review_activity_id = f"review-{attempt}"
    emit_activity(
        config,
        activity_id=review_activity_id,
        stage="review",
        title="Research Reviewer · Checking the draft",
        detail="Comparing the draft with the original task, planned questions, evidence coverage, and collected source links.",
        status="started",
        attempt=attempt,
        source_count=len(state.get("sources", []) or []),
    )
    report = state.get("draft_report", "")
    sources = state.get("sources", [])
    plan = state.get("research_plan", {}) or {}
    research_questions = plan.get("research_questions", []) if isinstance(plan, dict) else []
    report_outline = plan.get("report_outline", []) if isinstance(plan, dict) else []
    coverage_summary = state.get("coverage_summary", "")
    unanswered_questions = state.get("unanswered_questions", []) or []
    evidence = state.get("evidence", []) or []
    checks = state.get("claim_checks") or {}
    source_lines = []
    for index, source in enumerate(evidence or sources, start=1):
        quality = source_quality(source.get("url", ""))
        source_lines.append(
            f"- [Source {index}] {source.get('title', 'Untitled source')}: {source.get('url', '')} "
            f"(publisher estimate {quality['quality_score']}/100; tier {quality['quality_tier']}: "
            f"{quality['quality_label']}; {quality['quality_reason']})"
        )
    source_text = "\n".join(source_lines) or "No public source URLs were collected."

    decision = reviewer_llm.invoke([
        SystemMessage(content=RESEARCH_REVIEW_SYSTEM_PROMPT),
        HumanMessage(content=(
            f"Research task:\n{task}\n\n"
            f"Research attempt: {state.get('research_attempts', 0)} of 3\n\n"
            f"Planned research questions:\n{research_questions}\n\n"
            f"Planned report outline:\n{report_outline}\n\n"
            f"Evidence coverage assessment:\n{coverage_summary}\n\n"
            f"Known unanswered questions:\n{unanswered_questions}\n\n"
            f"Collected sources (publisher score is a domain-based prioritisation heuristic, not claim verification; tier 1 strongest, tier 4 weakest):\n{source_text}\n\n"
            f"Automated claim verification (figures matched against cited source text):\n"
            f"{checks.get('summary', 'Not available.')}\n"
            f"{verification_feedback(checks) or 'No unsupported figures were found.'}\n\n"
            f"Report to review:\n{report}"
        )),
    ])

    feedback = decision.feedback.strip()
    summary = decision.summary.strip()
    if not decision.approved and not feedback:
        feedback = "The report did not pass review. Improve coverage, evidence, and source-backed claims before resubmitting."
    if not summary:
        summary = "Approved by the research reviewer." if decision.approved else "The report needs revision."

    approved = bool(decision.approved)
    blocking_feedback = verification_feedback(checks)
    blocking_count = int(checks.get("blocking_count", 0) or 0)
    attempts_used = int(state.get("research_attempts", 0) or 0)
    needs_more_evidence = bool(decision.needs_more_evidence)
    if blocking_feedback and approved and blocking_count >= MIN_BLOCKING_CLAIMS_TO_REJECT and attempts_used < MAX_RESEARCH_ATTEMPTS:
        # A reviewer LLM cannot see every number; the figure check can. Unmatched figures force a rewrite.
        # The evidence is fine, only the draft misquotes it, so this goes to a cheap rewrite, not new searches.
        approved = False
        needs_more_evidence = False
        feedback = f"{blocking_feedback}\n\n{feedback}".strip()
        summary = f"Rejected by claim verification: {checks.get('blocking_count', 0)} cited claim(s) contain figures that the cited sources do not support."
    elif blocking_feedback and not approved:
        feedback = f"{blocking_feedback}\n\n{feedback}".strip()
    final_report = report
    report_is_final = approved or attempts_used >= MAX_RESEARCH_ATTEMPTS
    if blocking_feedback and report_is_final:
        # Any figures we could not confirm are always disclosed to the reader, never hidden.
        final_report = report + verification_note(checks)

    emit_activity(
        config,
        activity_id=review_activity_id,
        stage="review",
        title="Research Reviewer · Approved the report" if approved else "Reviewer requested improvements",
        detail=summary[:600],
        status="completed" if approved else "rejected",
        attempt=attempt,
        source_count=len(sources),
    )

    return {
        "review_approved": approved,
        "review_feedback": feedback,
        "review_summary": summary,
        "review_needs_more_evidence": needs_more_evidence,
        "draft_report": final_report,
    }
