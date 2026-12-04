import logging
from app.agents.orchestrator import nodes
from app.services.agent_service import _response_from_result

RID = "00000000-0000-0000-0000-000000000001"


def test_response_carries_engine_used():
    r = _response_from_result(RID, RID, "q", {"final_response": "Answer", "route": "research", "engine_used": "deep"}, 5)
    assert r.engine_used == "deep" and r.model_dump(mode="json")["engine_used"] == "deep"


def test_chat_response_has_no_engine():
    r = _response_from_result(RID, RID, "q", {"final_response": "Hi", "route": "chat", "engine_used": "standard"}, 5)
    assert r.engine_used is None


def test_research_run_logs_one_line(monkeypatch, caplog):
    class G:
        def invoke(self, *a, **k):
            return {"draft_report": "R", "engine_used": "deep", "research_attempts": 1, "evidence": [{}], "sources": []}
    monkeypatch.setattr(nodes, "research_graph", G())
    with caplog.at_level(logging.INFO, logger="research_agent.orchestrator"):
        nodes.research_subagent_node({"messages": [], "topic": "t"}, None)
    assert any("research_run engine=deep" in m for m in caplog.messages)


def test_deep_tools_emit_live_events():
    from app.agents.research.deep.engine import EvidenceCollector, build_tools
    events = []
    cfg = {"configurable": {"progress_callback": events.append}}
    c = EvidenceCollector({"research_task": "Compare X and Y"})
    c.batches = []
    _, plan, cov = build_tools(c, cfg)
    plan.invoke({"questions": ["What is alpha today?", "How does beta work?"], "report_outline": ["Summary"]})
    cov.invoke({"covered": ["What is alpha today?"], "unanswered": ["How does beta work?"], "summary": "beta is thin"})
    titles = [e["title"] for e in events]
    assert any("plan validated" in t for t in titles) and any("coverage" in t for t in titles)
    assert "1. What is alpha today?" in events[0]["detail"] and events[1]["unanswered_count"] == 1


def test_search_event_names_the_researcher_and_budget(monkeypatch):
    from app.agents.research.deep import engine
    events = []
    cfg = {"configurable": {"progress_callback": events.append}}
    c = engine.EvidenceCollector({})
    monkeypatch.setattr(c, "search", lambda q, cf: ("ok", {"results": [{}, {}]}, 1))
    c.total_searches = 1
    web, _, _ = engine.build_tools(c, cfg)
    web.invoke({"query": "alpha facts"})
    assert "Researcher 1 searched: alpha facts (2 results)" in events[0]["detail"] and "Searches 1/" in events[0]["detail"]
