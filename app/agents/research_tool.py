"""Research as a TOOL of the main agent loop (not a second system next to it)."""
from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.orchestrator.nodes import finalize_node, research_subagent_node


def run_research_task(
    *,
    topic: str,
    research_query: str,
    conversation_context: str = "",
    config: RunnableConfig | None = None,
) -> dict[str, Any]:
    """Run the research subagent and the final safety pass; return the same result dict the old graph produced."""
    state: dict[str, Any] = {
        "topic": topic,
        "conversation_context": conversation_context,
        "route": "research",
        "research_query": research_query or topic,
    }
    state.update(research_subagent_node(state, config))  # type: ignore[arg-type]
    state.update(finalize_node(state))                   # type: ignore[arg-type]
    state.setdefault("route", "research")
    return state
