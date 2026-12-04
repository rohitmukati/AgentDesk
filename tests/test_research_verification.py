from app.agents.research.sources import (
    classify_source,
    collect_evidence_from_batches,
    format_evidence,
    relevant_excerpt,
)
from app.agents.research.verification import (
    verification_feedback,
    verification_note,
    verify_report,
)

EVIDENCE = [
    {"title": "Anthropic: Building effective agents", "url": "https://www.anthropic.com/engineering/building-effective-agents",
     "content": "We recommend starting simple. Workflows use predefined code paths. In 2024 many teams shipped agents."},
    {"title": "OpenAI governance paper", "url": "http://cdn.openai.com/papers/practices.pdf",
     "content": "Even a 1% error rate per step compounds. Seven practices are proposed."},
    {"title": "Some YouTube video", "url": "https://www.youtube.com/watch?v=abc",
     "content": "Teams see a 40% drop in failures with guardrails."},
]


def issues(report):
    return {(item["issue"], tuple(item["figures"])) for item in verify_report(report, EVIDENCE)["flagged"]}


def test_supported_figure_passes():
    checks = verify_report("The paper proposes seven practices and a 1% per-step error rate compounds [Source 2].", EVIDENCE)
    assert checks["blocking_count"] == 0
    assert checks["supported_figures"] == 1


def test_unsupported_figure_is_flagged():
    checks = verify_report("A 95% step reliability falls to about 60% over ten steps [Source 2].", EVIDENCE)
    assert checks["blocking_count"] == 1
    assert checks["flagged"][0]["issue"] == "unsupported"
    assert "95%" in checks["flagged"][0]["figures"]


def test_misattributed_figure_points_to_real_source():
    checks = verify_report("Guardrails cut failures by 40% [Source 1].", EVIDENCE)
    item = checks["flagged"][0]
    assert item["issue"] == "misattributed"
    assert item["found_in"] == [3]


def test_derived_figures_are_not_flagged():
    checks = verify_report("Our calculation (derived) gives 59.9% end-to-end success after ten steps [Source 2].", EVIDENCE)
    assert checks["blocking_count"] == 0


def test_invalid_citation_number_is_flagged():
    assert ("invalid_citation", ()) in issues("Workflows use code paths [Source 9].")


def test_multi_source_citation_and_citation_after_period():
    report = "Seven practices exist and 1% errors compound. [Source 1, Source 2]"
    assert verify_report(report, EVIDENCE)["blocking_count"] == 0


def test_table_rows_and_sources_section_are_handled():
    report = (
        "| Tier | Note |\n| --- | --- |\n| Low | 40% fewer failures [Source 3] |\n\n"
        "## Sources\n\n* [Source 1] Building effective agents\n\nhttps://www.anthropic.com/engineering/building-effective-agents\n"
    )
    checks = verify_report(report, EVIDENCE)
    assert checks["blocking_count"] == 0
    assert len(checks["weak"]) == 1  # figure only backed by a video


def test_small_integers_and_urls_do_not_trigger_checks():
    checks = verify_report("There are 3 patterns, see https://example.com/12345 [Source 1].", EVIDENCE)
    assert checks["checked_figures"] == 0


def test_feedback_and_note_text():
    checks = verify_report("A 95% rate holds [Source 2].", EVIDENCE)
    assert "95%" in verification_feedback(checks)
    assert "Verification note" in verification_note(checks)
    assert verification_feedback(verify_report("Nothing numeric here [Source 1].", EVIDENCE)) == ""


def test_classify_source_tiers():
    assert classify_source("https://arxiv.org/abs/2507.21504")[0] == 1
    assert classify_source("https://docs.example.com/guide")[0] == 1
    assert classify_source("https://www.reuters.com/x")[0] == 2
    assert classify_source("https://acme-blog.com/post")[0] == 3
    assert classify_source("https://www.youtube.com/watch?v=1")[0] == 4
    assert classify_source("https://medium.com/@a/b")[0] == 4


def test_evidence_prefers_strong_sources_and_caps_domains():
    results = [{"title": f"t{i}", "url": url, "content": "x"} for i, url in enumerate([
        "https://www.youtube.com/watch?v=1",
        "https://blog.example.com/a", "https://blog.example.com/b", "https://blog.example.com/c",
        "https://arxiv.org/abs/1",
    ])]
    evidence = collect_evidence_from_batches([{"results": results}], max_sources=4)
    urls = [item["url"] for item in evidence]
    assert urls[0] == "https://arxiv.org/abs/1"
    assert sum("blog.example.com" in url for url in urls) == 2
    assert "Source type: primary" in format_evidence(evidence)


def test_relevant_excerpt_prefers_query_matching_paragraphs():
    raw = (
        "Accept all cookies and subscribe to our newsletter today for updates.\n\n"
        "Enterprise pricing plans include billing, invoices and seat management for large teams everywhere.\n\n"
        "Guardrails and human oversight are required for high consequence agent actions in production systems."
    )
    excerpt = relevant_excerpt(raw, "agent guardrails human oversight", limit=140)
    assert "Guardrails and human oversight" in excerpt
    assert "pricing" not in excerpt


def _review(monkeypatch, attempts, report="A 95% rate holds [Source 2]."):
    from types import SimpleNamespace

    import app.agents.research.reviewer as reviewer

    decision = reviewer.ResearchReviewDecision(approved=True, feedback="", summary="Looks good.")
    monkeypatch.setattr(reviewer, "reviewer_llm", SimpleNamespace(invoke=lambda messages: decision))
    state = {
        "research_task": "t", "research_attempts": attempts, "draft_report": report,
        "evidence": EVIDENCE, "sources": [], "claim_checks": verify_report(report, EVIDENCE),
    }
    return reviewer.research_reviewer_node(state)


def test_reviewer_cannot_approve_report_with_unsupported_figures(monkeypatch):
    result = _review(monkeypatch, attempts=1)
    assert result["review_approved"] is False
    assert "95%" in result["review_feedback"]


def test_verification_rejection_goes_to_cheap_rewrite_not_new_searches(monkeypatch):
    from app.agents.research.routing import route_after_reviewer

    result = _review(monkeypatch, attempts=1)
    assert result["review_needs_more_evidence"] is False
    state = {"research_attempts": 1, **result}
    assert route_after_reviewer(state) == "rewrite"


def test_missing_evidence_still_triggers_full_revision():
    from app.agents.research.routing import route_after_reviewer

    state = {"review_approved": False, "research_attempts": 1, "review_needs_more_evidence": True}
    assert route_after_reviewer(state) == "prepare_revision"
    state["review_needs_more_evidence"] = False
    assert route_after_reviewer(state) == "rewrite"
    state["research_attempts"] = 3
    assert route_after_reviewer(state) == "end"


def test_years_are_checked_against_source_text():
    assert verify_report("Many teams shipped agents in 2024 [Source 1].", EVIDENCE)["blocking_count"] == 0
    assert verify_report("Many teams shipped agents in 2031 [Source 1].", EVIDENCE)["blocking_count"] == 1


def test_published_date_is_part_of_verifiable_evidence():
    batches = [{"results": [{
        "title": "Agent guide", "url": "https://example.com/guide",
        "content": "Agents need guardrails.", "published_date": "2025-03-14",
    }]}]
    evidence = collect_evidence_from_batches(batches)
    assert "2025-03-14" in evidence[0]["content"]
    checks = verify_report("The guide was published in 2025 [Source 1].", evidence)
    assert checks["blocking_count"] == 0


def test_final_attempt_appends_verification_note_instead_of_looping(monkeypatch):
    result = _review(monkeypatch, attempts=3)
    assert result["review_approved"] is True
    assert "Verification note" in result["draft_report"]
