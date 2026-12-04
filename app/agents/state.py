from typing import Any, Literal
from typing_extensions import TypedDict


class AgentState(TypedDict, total=False):
    topic: str

    conversation_context: str


    # Which result the Deep Agent produced: "deep" (complete) or "deep_partial" (some questions unanswered / stopped early).
    engine_used: str

    route: Literal["chat", "research"]

    final_response: str

    research_query: str

    draft_report: str

    review_approved: bool

    review_feedback: str

    review_summary: str

    research_attempts: int

    sources: list[dict[str, Any]]

    # Numbered evidence the report was written from. Kept in graph state (never returned by the API) so
    # evaluations can check every citation, link and figure against the text the writer actually saw.
    evidence: list[dict[str, Any]]

    # Deep research only: questions the evidence does not support, and why the run stopped early ("", error, time, tokens).
    unanswered_questions: list[str]

    research_stop_reason: str
