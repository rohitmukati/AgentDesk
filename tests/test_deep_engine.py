"""Offline tests for the deep-agent engine's guard rails (no model, no network)."""
from app.agents.research.deep import engine
from app.agents.research.deep.engine import EvidenceCollector, build_tools


def _fake_run(query, config=None, activity_id="s", stage="searching", attempt=1, round_number=0):
    return {"query": query, "answer": "", "error": "", "results": [
        {"title": f"T {i}", "url": f"https://example.com/{abs(hash(query)) % 999}/{i}", "content": "x" * 900}
        for i in range(7)
    ]}


def test_duplicate_queries_are_not_searched_twice(monkeypatch):
    monkeypatch.setattr(engine, "_run_one_query", _fake_run)
    collector = EvidenceCollector({})
    web_search, _, _ = build_tools(collector, None)
    assert "Search 1/" in web_search.invoke({"query": "qdrant pricing official"})
    assert "already searched" in web_search.invoke({"query": "  Qdrant   PRICING official "})
    assert collector.total_searches == 1


def test_budget_is_enforced_in_code(monkeypatch):
    monkeypatch.setattr(engine, "_run_one_query", _fake_run)
    collector = EvidenceCollector({})
    web_search, _, _ = build_tools(collector, None)
    for i in range(engine.MAX_TOTAL_SEARCHES):
        web_search.invoke({"query": f"query {i}"})
    assert "budget is used up" in web_search.invoke({"query": "one more"})
    assert collector.total_searches == engine.MAX_TOTAL_SEARCHES
    assert len(collector.batches) == engine.MAX_TOTAL_SEARCHES


def test_agent_sees_short_excerpts_but_writer_keeps_full_text(monkeypatch):
    monkeypatch.setattr(engine, "_run_one_query", _fake_run)
    collector = EvidenceCollector({})
    web_search, _, _ = build_tools(collector, None)
    shown = web_search.invoke({"query": "q"})
    assert shown.count("https://example.com/") == engine.RESULTS_SHOWN_TO_AGENT
    assert len(collector.batches[0]["results"][0]["content"]) == 900


def test_plan_and_coverage_are_recorded():
    collector = EvidenceCollector({})
    _, record_plan, record_coverage = build_tools(collector, None)
    record_plan.invoke({"questions": ["what is alpha", "what is beta"], "report_outline": ["Summary"]})
    record_coverage.invoke({"covered": ["what is alpha"], "unanswered": ["what is beta"], "summary": "b is thin"})
    assert collector.questions == ["what is alpha", "what is beta"] and collector.unanswered == ["what is beta"]
