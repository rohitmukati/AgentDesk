"""Shared fakes for the single agent loop (there is no router any more)."""
from __future__ import annotations

import app.services.agent_service as agent_service


def install_fake_agent(monkeypatch, graph) -> None:
    """Make the non-streaming request path call `graph.invoke(state, config)` instead of the real agent loop.

    The state mirrors what the old graph received (topic + optional conversation_context), so tests can still assert on
    what the agent was given (for example the saved memory), without any model call."""

    def runner(request, owner_id, conversation_id, context, request_id, slot_claimed):
        state = {"topic": request.query}
        if context:
            state["conversation_context"] = context
        return graph.invoke(state, {})

    monkeypatch.setattr(agent_service, "_run_main_agent_once", runner)
