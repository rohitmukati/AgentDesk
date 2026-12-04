from app.agents.research.routing import MAX_RESEARCH_ATTEMPTS, route_after_reviewer


def test_reviewer_approval_ends_research_workflow():
    assert route_after_reviewer({"review_approved": True, "research_attempts": 1}) == "end"


def test_rejected_review_retries_when_attempts_remain():
    assert route_after_reviewer({"review_approved": False, "research_attempts": 1}) == "prepare_revision"


def test_rejected_review_stops_at_attempt_limit():
    assert route_after_reviewer({"review_approved": False, "research_attempts": MAX_RESEARCH_ATTEMPTS}) == "end"


def test_writing_only_rejection_rewrites_from_the_evidence_already_collected():
    state = {"review_approved": False, "research_attempts": 1, "review_needs_more_evidence": False}
    assert route_after_reviewer(state) == "rewrite"


def test_missing_evidence_sends_the_deep_agent_back_to_research():
    state = {"review_approved": False, "research_attempts": 1, "review_needs_more_evidence": True}
    assert route_after_reviewer(state) == "prepare_revision"
