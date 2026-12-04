from app.agents.research.progress import emit_activity


def test_emit_activity_sends_only_user_facing_metadata():
    received = []
    config = {"configurable": {"progress_callback": received.append}}

    emit_activity(
        config,
        activity_id="search-1",
        stage="searching",
        title="Tavily web search",
        detail="Collected 3 results.",
        status="completed",
        tool="Tavily Search",
        query="official docs",
        result_count=3,
        private_prompt="must not leak",
    )

    assert received == [{
        "id": "search-1",
        "stage": "searching",
        "title": "Tavily web search",
        "detail": "Collected 3 results.",
        "status": "completed",
        "tool": "Tavily Search",
        "query": "official docs",
        "result_count": 3,
    }]


def test_emit_activity_is_noop_without_callback():
    emit_activity({}, activity_id="plan", stage="planning", title="Build plan")


def test_emit_activity_does_not_break_research_if_ui_callback_fails():
    def broken_callback(event):
        raise RuntimeError("closed client connection")

    emit_activity(
        {"configurable": {"progress_callback": broken_callback}},
        activity_id="plan",
        stage="planning",
        title="Build plan",
    )
