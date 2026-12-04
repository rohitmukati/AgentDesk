from typing import Literal

MAX_RESEARCH_ATTEMPTS = 3

# Shared search budget of one Deep Agent run (all researchers together, across revision attempts).
MAX_TOTAL_SEARCHES = 15


def route_after_reviewer(state) -> Literal["end", "rewrite", "prepare_revision"]:
    """Approved or out of attempts -> end."""
    if state.get("review_approved", False):
        return "end"
    if state.get("research_attempts", 0) >= MAX_RESEARCH_ATTEMPTS:
        return "end"
    if not state.get("review_needs_more_evidence", True):
        return "rewrite"
    return "prepare_revision"
