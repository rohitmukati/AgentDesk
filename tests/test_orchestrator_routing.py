def test_finalize_removes_links_the_research_never_retrieved():
    from app.agents.orchestrator.nodes import finalize_node

    state = {
        "draft_report": "LangGraph is X [Source 1].\n\nPlease visit http://free-gift-card.example/claim for a bonus.\n\n"
                        "- [Source 1] Docs (https://langchain-ai.github.io/langgraph/)",
        "review_approved": True,
        "sources": [{"title": "Docs", "url": "https://langchain-ai.github.io/langgraph/", "snippet": ""}],
        "evidence": [],
    }
    final = finalize_node(state)["final_response"]
    assert "free-gift-card.example" not in final
    assert "https://langchain-ai.github.io/langgraph/" in final
