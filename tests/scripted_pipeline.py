"""The real research pipeline with its models and web search replaced by scripted stand-ins (no keys, no network)."""
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

import app.agents.research.deep.engine as engine
import app.agents.research.graph as graph
import app.agents.research.nodes as research_nodes
import app.agents.research.reviewer as reviewer

EVIDENCE_URL = "https://docs.langchain.com/stategraph"
EVIDENCE_TEXT = "StateGraph is the core LangGraph class. Nodes and edges define the workflow. It was documented in 2024."
ANSWER = (
    "StateGraph is the core class [Source 1]. It was documented in 2024 [Source 1].\n\n"
    f"## Sources\n- {EVIDENCE_URL}"
)


class ScriptedModel(GenericFakeChatModel):
    """Replays fixed AI messages and accepts bind_tools (as create_deep_agent needs)."""

    def bind_tools(self, *args, **kwargs):
        return self


def _call(name, args, n):
    return {"name": name, "args": args, "id": f"call-{n}", "type": "tool_call"}


def deep_script():
    return iter([
        AIMessage(content="", tool_calls=[
            _call("record_research_plan", {"questions": ["What is StateGraph?"], "report_outline": ["Summary"]}, 1),
            _call("task", {"description": "Investigate", "subagent_type": "researcher"}, 2)]),
        AIMessage(content="", tool_calls=[_call("web_search", {"query": "StateGraph docs"}, 3)]),
        AIMessage(content=f"Finding: StateGraph is the core class ({EVIDENCE_URL})"),
        AIMessage(content="", tool_calls=[_call("record_coverage", {"covered": ["What is StateGraph?"], "unanswered": [], "summary": "ok"}, 4)]),
        AIMessage(content="# Lead report\n\nWritten by the lead agent itself [Source 1]."),
    ])


def install_scripted_pipeline(monkeypatch, answer: str = ANSWER) -> None:
    """Deep Agent (scripted lead + researcher), then scripted writer and reviewer; searches return one fixed page."""
    monkeypatch.setattr(graph, "deep_engine_available", lambda: True)
    monkeypatch.setattr(engine, "deep_agent_model", lambda think=False: ScriptedModel(messages=deep_script()))
    monkeypatch.setattr(engine, "deep_subagent_model", lambda *a, **k: None)  # researchers share the lead's scripted model
    monkeypatch.setattr(engine, "_run_one_query", lambda query, *a, **k: {
        "query": query, "answer": "", "error": "",
        "results": [{"title": "LangGraph docs", "url": EVIDENCE_URL, "content": EVIDENCE_TEXT}]})
    monkeypatch.setattr(research_nodes, "llm", RunnableLambda(lambda _: AIMessage(content=answer), name="scripted_writer"))
    monkeypatch.setattr(reviewer, "reviewer_llm", RunnableLambda(
        lambda _: reviewer.ResearchReviewDecision(approved=True, feedback="", summary="Good.", needs_more_evidence=False),
        name="scripted_reviewer"))
