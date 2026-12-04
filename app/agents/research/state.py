from typing import Any

from langgraph.graph import MessagesState


class ResearchState(MessagesState, total=False):
    search_count: int
    total_search_count: int
    research_task: str
    engine_used: str
    research_plan: dict[str, Any]
    completed_queries: list[str]
    search_batches: list[dict[str, Any]]
    query_errors: list[str]
    covered_questions: list[str]
    unanswered_questions: list[str]
    coverage_summary: str
    draft_report: str
    research_attempts: int
    review_approved: bool
    review_feedback: str
    review_summary: str
    review_needs_more_evidence: bool
    sources: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    claim_checks: dict[str, Any]
    research_stop_reason: str
