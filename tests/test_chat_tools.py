import asyncio
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from langchain_core.messages import AIMessage, ToolMessage

import app.services.agent_service as agent_service
from app.agents import chat_tools
from app.api.schemas import AgentRequest
from app.services.connector_runtime import begin_connectors, connector_hint, end_connectors
from tests.test_connectors import make_session
from tests.test_streaming import FakeStreamingLLM, _collect, install_fake_langchain, parse_events, setup_store


class ScriptedModel:
    """Stands in for a tool-calling chat model: replies come from a script, one per call."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def bind_tools(self, tools):
        return self

    def stream(self, messages):
        self.seen.append(list(messages))
        yield self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def call(name="c0_search_notes", args=None, call_id="1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args or {"q": "plan"}, "id": call_id}])


@pytest.fixture
def no_web(monkeypatch):
    monkeypatch.setattr(chat_tools, "search_available", lambda: False)


@pytest.fixture
def web(monkeypatch):
    """Web search on, with a scripted Tavily."""
    results = {"results": [
        {"title": "Election results", "url": "https://news.example.org/a", "content": "Party X won 52 seats.", "published_date": "2026-11-05"},
        {"title": "Analysis", "url": "https://other.example.com/b", "content": "What it means."},
    ]}
    searches = []
    monkeypatch.setattr(chat_tools, "search_available", lambda: True)
    monkeypatch.setattr(chat_tools, "quick_search", lambda query, topic="general": (searches.append((query, topic)), results)[1])
    return searches


# ── the loop ────────────────────────────────────────────────────────────────

def test_loop_calls_the_tool_then_answers_from_its_result(no_web):
    session = make_session()
    model = ScriptedModel([call(), AIMessage(content="You have 2 notes about the plan.")])
    answer = chat_tools.run_chat_agent(session, "Find my notes about the plan", model=model)
    assert answer.text == "You have 2 notes about the plan." and answer.sources == []
    assert session.calls == 1
    final_input = model.seen[-1]
    tool_message = next(m for m in final_input if isinstance(m, ToolMessage))
    assert "found 2 notes" in tool_message.content and "untrusted" in tool_message.content
    assert "Notes (search_notes)" in final_input[0].content  # the system prompt names the connected tools
    assert "web_search" not in final_input[0].content        # no Tavily key: the model is not told about web search


def test_loop_without_a_tool_call_just_answers(no_web):
    session = make_session()
    answer = chat_tools.run_chat_agent(session, "What is 2+2?", model=ScriptedModel([AIMessage(content="4")]))
    assert answer.text == "4" and session.calls == 0


def test_no_tools_at_all_still_answers(no_web):
    model = ScriptedModel([AIMessage(content="Hi!")])
    assert chat_tools.run_chat_agent(None, "hello there friend", model=model).text == "Hi!"


def test_unknown_tool_and_extra_calls_get_a_reply_instead_of_crashing(no_web):
    session = make_session()
    many = AIMessage(content="", tool_calls=[{"name": "nope", "args": {}, "id": str(i)} for i in range(chat_tools.MAX_CALLS_PER_ROUND + 2)])
    model = ScriptedModel([many, AIMessage(content="Done.")])
    assert chat_tools.run_chat_agent(session, "x", model=model).text == "Done."
    replies = [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)]
    assert len(replies) == chat_tools.MAX_CALLS_PER_ROUND + 2
    assert replies.count("Unknown tool.") == chat_tools.MAX_CALLS_PER_ROUND


def test_loop_stops_after_max_rounds_and_still_answers(monkeypatch, no_web):
    monkeypatch.setattr(chat_tools, "MAX_ROUNDS", 2)

    class Bound:
        rounds = 0

        def stream(self, messages):
            Bound.rounds += 1
            yield call(call_id=str(Bound.rounds))

    class Model:
        def bind_tools(self, tools):
            return Bound()

        def stream(self, messages):  # the final, tool-less answer
            yield AIMessage(content="Here is what I found.")

    session = make_session()
    assert chat_tools.run_chat_agent(session, "x", model=Model()).text == "Here is what I found."
    assert Bound.rounds == 2 and session.calls == 2


def test_answer_text_is_streamed_as_it_arrives(no_web):
    pieces = []
    model = ScriptedModel([AIMessage(content="Hello world.")])
    answer = chat_tools.run_chat_agent(None, "hi", model=model, on_token=pieces.append)
    assert "".join(pieces).strip() == answer.text == "Hello world."


def test_a_write_tool_that_needs_approval_is_skipped_without_the_chat_window():
    session = make_session()
    session.connectors[0]["tools"][0]["approval"] = "ask"  # no gate: not an interactive request
    (tool,) = session.tools()
    assert "approval" in tool.invoke({"q": "x"}).lower() and session.calls == 0


def test_router_hint_depends_on_who_can_call_the_tools():
    token = begin_connectors(make_session())
    try:
        assert "choose chat" in connector_hint(chat_tools=True)
        assert "choose research" in connector_hint() and "choose chat" not in connector_hint()
    finally:
        end_connectors(token)
    assert connector_hint(chat_tools=True) == ""


def test_tools_available_needs_connectors_or_configured_web_search(monkeypatch):
    monkeypatch.setattr(chat_tools, "search_available", lambda: False)
    assert not chat_tools.tools_available(None) and chat_tools.tools_available(make_session())
    monkeypatch.setattr(chat_tools, "search_available", lambda: True)
    assert chat_tools.tools_available(None)


# ── web search for current affairs ──────────────────────────────────────────

def test_web_search_answers_with_sources_and_cards(web):
    events = []
    config = {"configurable": {"progress_callback": events.append}}
    model = ScriptedModel([
        call("web_search", {"query": "election result today", "topic": "news"}),
        AIMessage(content="Party X won 52 seats ([News](https://news.example.org/a))."),
    ])
    answer = chat_tools.run_chat_agent(None, "Who won the election?", config, model=model)
    assert web == [("election result today", "news")]
    assert answer.text == "Party X won 52 seats ([News](https://news.example.org/a))."
    assert answer.searches == 1 and [s["url"] for s in answer.sources] == ["https://news.example.org/a", "https://other.example.com/b"]
    prompt = model.seen[0][0].content
    assert "web_search" in prompt and "Today's date is" in prompt
    tool_text = next(m for m in model.seen[-1] if isinstance(m, ToolMessage)).content
    assert "https://news.example.org/a" in tool_text and "Party X won 52 seats." in tool_text and "untrusted" in tool_text
    card = [e for e in events if e.get("call_id") == "web-1"]
    assert [e["status"] for e in card] == ["started", "completed"]
    assert card[0]["tool_name"] == "web_search" and json.loads(card[0]["arguments"])["topic"] == "news"
    assert "Election results" in card[-1]["preview"]


def test_links_the_search_never_returned_are_removed_from_the_answer(web):
    model = ScriptedModel([
        call("web_search", {"query": "x"}),
        AIMessage(content="See [good](https://news.example.org/a) and [made up](https://invented.example.net/zzz)."),
    ])
    text = chat_tools.run_chat_agent(None, "q", model=model).text
    assert "https://news.example.org/a" in text and "invented.example.net" not in text


def test_web_search_is_limited_per_answer(web, monkeypatch):
    monkeypatch.setattr(chat_tools, "MAX_SEARCHES", 2)
    search = chat_tools._WebSearch(None)
    for n in range(2):
        assert "Web results" in search.run(f"q{n}")
    assert "limit reached" in search.run("q3") and len(web) == 2


def test_a_failed_search_is_reported_to_the_model_not_raised(monkeypatch):
    monkeypatch.setattr(chat_tools, "search_available", lambda: True)

    def boom(query, topic="general"):
        raise RuntimeError("tavily down")

    monkeypatch.setattr(chat_tools, "quick_search", boom)
    events = []
    search = chat_tools._WebSearch({"configurable": {"progress_callback": events.append}})
    assert "failed" in search.run("anything").lower()
    assert events[-1]["status"] == "failed"


def test_web_search_is_not_offered_without_a_tavily_key(no_web):
    model = ScriptedModel([AIMessage(content="ok")])
    chat_tools.run_chat_agent(None, "news today?", model=model)
    assert "web_search" not in model.seen[0][0].content


def test_think_picks_the_high_effort_model(monkeypatch):
    from app.core.request_keys import ProviderKeys, set_request_keys
    from app.llm import gemini

    built = []
    monkeypatch.delenv("DEEP_LEAD_MODEL", raising=False)
    monkeypatch.setattr(gemini, "_chat_gemini", lambda model, key, effort: built.append(effort) or effort)
    monkeypatch.setattr(gemini, "_deep_gemini", lambda model, key, effort: built.append(effort) or effort)
    set_request_keys(ProviderKeys(google="g", tavily="t", groq=None))
    assert gemini.chat_agent_model(False) == gemini.GEMINI_CHAT_REASONING_EFFORT
    assert gemini.chat_agent_model(True) == gemini.GEMINI_THINK_REASONING_EFFORT
    assert gemini.deep_agent_model(think=True) == gemini.GEMINI_THINK_REASONING_EFFORT
    assert gemini.GEMINI_CHAT_REASONING_EFFORT != gemini.GEMINI_THINK_REASONING_EFFORT


def test_deep_model_overrides_pass_reasoning_effort(monkeypatch):
    from app.core.request_keys import ProviderKeys, set_request_keys
    from app.llm import gemini

    monkeypatch.setenv("DEEP_LEAD_MODEL", "gemini-lead-test")
    monkeypatch.setenv("DEEP_SUBAGENT_MODEL", "gemini-worker-test")
    monkeypatch.setattr(gemini, "_deep_gemini", lambda model, key, effort: (model, key, effort))
    set_request_keys(ProviderKeys(google="request-google-key", tavily=None, groq=None))

    assert gemini.deep_agent_model(think=True) == (
        "gemini-lead-test", "request-google-key", gemini.GEMINI_THINK_REASONING_EFFORT
    )
    assert gemini.deep_subagent_model() == (
        "gemini-worker-test", "request-google-key", gemini.GEMINI_MAIN_REASONING_EFFORT
    )


def test_quick_search_uses_the_news_topic_without_raw_page_text(monkeypatch):
    from app.core.request_keys import ProviderKeys, set_request_keys
    from app.tools import web_search

    made = []

    class FakeTavily:
        def __init__(self, **kwargs):
            made.append(kwargs)

        def invoke(self, args):
            return {"results": []}

    web_search._build_quick.cache_clear()
    monkeypatch.setattr(web_search, "TavilySearch", FakeTavily)
    set_request_keys(ProviderKeys(google="g", tavily="key-1", groq=None))
    web_search.quick_search("latest news", "news")
    assert made[0]["topic"] == "news" and made[0]["include_raw_content"] is False
    web_search._build_quick.cache_clear()


# ── the chat window ─────────────────────────────────────────────────────────

def run_stream(monkeypatch, tmp_path, query, session, fake_agent=None, *, research_mode="standard", think=False, available=True, think_model=None):
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, FakeStreamingLLM())
    if think_model is not None:
        import sys
        sys.modules["app.llm.gemini"].think_llm = think_model
    monkeypatch.setattr(agent_service.connector_service, "load_session", lambda owner: session)
    monkeypatch.setattr(agent_service, "tools_available", lambda s: available or bool(s))
    if fake_agent is not None:
        monkeypatch.setattr(agent_service, "run_chat_agent", fake_agent)
    request = AgentRequest(query=query, conversation_id=UUID(conversation_id), research_mode=research_mode, think=think)
    frames = asyncio.run(_collect(agent_service.stream_agent_events(request, "owner-a", conversation_id)))
    return parse_events(frames), store, conversation_id


def test_chat_message_goes_to_the_assistant(monkeypatch, tmp_path):
    seen = {}

    def fake_agent(session, message, config, *, think=False, on_token=None, **_):
        seen.update(message=message, think=think)
        config["configurable"]["progress_callback"]({
            "id": "web-1", "call_id": "web-1", "stage": "searching", "title": "Web search · x", "status": "started",
            "tool": "Web search", "tool_name": "web_search",
        })
        on_token("Party X ")
        on_token("won.")
        return chat_tools.ChatAnswer(text="Party X won.", sources=[{"title": "News", "url": "https://news.example.org/a", "snippet": "s"}], searches=1)

    events, store, conversation_id = run_stream(monkeypatch, tmp_path, "Who won the election today?", None, fake_agent, think=True)
    assert seen["think"] is True and "Who won the election today?" in seen["message"]
    assert next(d for n, d in events if n == "route")["route"] == "chat"
    assert not any(n == "activity" and d.get("id") == "routing" for n, d in events)
    assert next(d for n, d in events if n == "activity" and d["id"] == "web-1")["tool_name"] == "web_search"
    assert "".join(d["text"] for n, d in events if n == "token") == "Party X won."
    done = next(d for n, d in events if n == "done")
    assert done["route"] == "chat" and done["final_response"] == "Party X won." and done["sources"][0]["url"] == "https://news.example.org/a"
    assert store.get_messages("owner-a", conversation_id)[0][-1]["content"] == "Party X won."


def test_connector_actions_go_through_the_same_assistant(monkeypatch, tmp_path):
    seen = {}

    def fake_agent(session, message, config, **_):
        seen["session"] = session
        return chat_tools.ChatAnswer(text="Added the note.")

    session = make_session()
    events, *_ = run_stream(monkeypatch, tmp_path, "Notes me ek note add karo: Demo test note", session, fake_agent)
    assert seen["session"] is session
    assert next(d for n, d in events if n == "done")["final_response"] == "Added the note."


def test_think_uses_the_high_effort_model_when_no_tools_are_available(monkeypatch, tmp_path):
    class ThinkingStream:
        messages = None

        async def astream(self, messages, config=None):
            self.messages = messages
            yield SimpleNamespace(content="A more considered answer.")

    thinking_model = ThinkingStream()
    events, *_ = run_stream(
        monkeypatch, tmp_path, "Explain a difficult concept", None,
        think=True, available=False, think_model=thinking_model,
    )
    assert thinking_model.messages is not None
    assert "A more considered answer." == "".join(data["text"] for name, data in events if name == "token")


def test_research_switch_runs_research_as_a_tool_call_of_the_main_agent_loop(monkeypatch, tmp_path):
    """Deep Research is not a second system: the SAME loop runs it, with the research call already decided."""
    seen = {}
    fake_result = {"route": "research", "final_response": "Verified report.", "engine_used": "deep", "research_attempts": 1,
                   "sources": [{"title": "Docs", "url": "https://docs.example.org", "snippet": "d"}]}

    def fake_agent(session, message, config, *, research_runner=None, force_research=None, **_):
        seen.update(message=message, force=force_research, has_runner=callable(research_runner))
        config["configurable"]["progress_callback"]({"id": "deep-agent-1", "stage": "planning", "title": "Deep", "status": "started"})
        return chat_tools.ChatAnswer(text="Verified report.", research=fake_result)

    events, *_ = run_stream(monkeypatch, tmp_path, "Compare vector databases in depth", None, fake_agent, research_mode="deep")
    assert seen["force"] is True and seen["has_runner"] and "Compare vector databases" in seen["message"]
    assert next(d for n, d in events if n == "route")["route"] == "research"
    assert any(n == "activity" and d["id"] == "deep-agent-1" for n, d in events)
    done = next(d for n, d in events if n == "done")
    assert done["route"] == "research" and done["engine_used"] == "deep" and done["final_response"] == "Verified report."


def test_the_model_can_delegate_to_research_and_the_report_is_delivered_as_is(monkeypatch):
    calls = []

    def runner(task):
        calls.append(task)
        return {"route": "research", "final_response": "VERIFIED REPORT [Source 1]", "engine_used": "deep", "sources": []}

    model = ScriptedModel([call("research_report", {"task": "Compare X and Y with sources"}), AIMessage(content="I rewrote it badly.")])
    answer = chat_tools.run_chat_agent(None, "Do an in-depth sourced comparison of X and Y", model=model,
                                       research_runner=runner, allow_auto_research=True)
    assert calls == ["Compare X and Y with sources"]
    assert answer.text == "VERIFIED REPORT [Source 1]" and answer.research["engine_used"] == "deep"
    assert len(model.seen) == 1                                   # no second model turn: the report is not rewritten


def test_research_tool_is_not_offered_unless_the_operator_allows_it(monkeypatch):
    model = ScriptedModel([AIMessage(content="plain answer")])
    chat_tools.run_chat_agent(None, "hi", model=model, research_runner=lambda t: {}, allow_auto_research=False)
    assert "research_report" not in model.seen[0][0].content
    model = ScriptedModel([AIMessage(content="plain answer")])
    chat_tools.run_chat_agent(None, "hi", model=model, research_runner=lambda t: {}, allow_auto_research=True)
    assert "research_report" in model.seen[0][0].content


def test_forced_research_makes_no_model_call(monkeypatch):
    model = ScriptedModel([AIMessage(content="must not be used")])
    result = {"route": "research", "final_response": "R", "sources": [{"title": "t", "url": "https://a.example/x", "snippet": ""}]}
    answer = chat_tools.run_chat_agent(None, "task", model=model, research_runner=lambda t: dict(result), force_research=True)
    assert model.seen == [] and answer.text == "R" and answer.research["route"] == "research" and answer.sources[0]["url"] == "https://a.example/x"


def test_research_runs_once_per_answer(monkeypatch):
    runs = []
    runner = lambda t: (runs.append(t), {"final_response": "R1", "sources": []})[1]
    model = ScriptedModel([AIMessage(content="", tool_calls=[
        {"name": "research_report", "args": {"task": "a"}, "id": "1"}, {"name": "research_report", "args": {"task": "b"}, "id": "2"}])])
    answer = chat_tools.run_chat_agent(None, "x", model=model, research_runner=runner, allow_auto_research=True)
    assert runs == ["a"] and answer.text == "R1"


def test_run_research_task_has_no_router_and_applies_the_final_safety_pass(monkeypatch):
    from app.agents import research_tool
    from app.agents.research_tool import run_research_task

    seen = {}
    monkeypatch.setattr(research_tool, "research_subagent_node", lambda state, config: (seen.update(state=dict(state)), {
        "draft_report": "Report [Source 1] https://made-up.example/x", "sources": [], "evidence": [], "engine_used": "deep"})[1])
    out = run_research_task(topic="t", research_query="q", conversation_context="ctx")
    assert "research_engine" not in seen["state"] and seen["state"]["research_query"] == "q"
    assert out["route"] == "research" and out["engine_used"] == "deep"
    assert "made-up.example" not in out["final_response"]          # finalize_node's URL grounding still runs


def test_chat_without_any_tool_keeps_the_plain_streaming_path(monkeypatch, tmp_path):
    def must_not_run(*_a, **_k):
        raise AssertionError("nothing to call: the plain path (with its Groq fallback) must answer")

    events, *_ = run_stream(monkeypatch, tmp_path, "Explain what a mutex is", None, must_not_run, available=False)
    assert "".join(d["text"] for n, d in events if n == "token") == "Hello there!"


def test_greetings_never_start_the_assistant_loop(monkeypatch, tmp_path):
    def must_not_run(*_a, **_k):
        raise AssertionError("small talk must not start the assistant loop")

    events, *_ = run_stream(monkeypatch, tmp_path, "Hello", make_session(), must_not_run)
    assert "".join(d["text"] for n, d in events if n == "token") == "Hello there!"


def test_assistant_failure_is_reported_not_swallowed(monkeypatch, tmp_path):
    def broken(*_a, **_k):
        raise RuntimeError("model exploded")

    events, *_ = run_stream(monkeypatch, tmp_path, "Find my notes on the plan", make_session(), broken)
    assert any(n == "error" for n, _ in events) and not any(n == "done" for n, _ in events)


def test_there_is_no_router_or_legacy_switch_any_more():
    """One agent loop only: the old router path and its CHAT_AGENT_ENABLED rollback switch are gone."""
    for name in ("CHAT_AGENT_ENABLED", "get_stream_router", "get_main_graph", "StreamRouteDecision"):
        assert not hasattr(agent_service, name), name


# ── tool cards: what the chat shows for each call ───────────────────────────

def test_tool_events_carry_one_call_id_arguments_and_a_result_preview():
    events = []
    session = make_session()
    session.config = {"configurable": {"progress_callback": events.append}}
    (tool,) = session.tools()
    tool.invoke({"q": "plan"})
    tool.invoke({"q": "other"})
    first = [e for e in events if e.get("call_id") == "call-1"]
    assert [e["status"] for e in first] == ["started", "completed"]
    assert first[0]["tool_name"] == "search_notes" and first[0]["tool"] == "Notes"
    assert first[0]["arguments"] == '{"q": "plan"}'
    assert first[-1]["preview"] == "found 2 notes"
    assert {e["call_id"] for e in events} == {"call-1", "call-2"}


def test_a_failed_call_still_gives_the_card_an_error_text():
    events = []
    session = make_session(call_result={"content": [{"type": "text", "text": "boom"}], "isError": True})
    session.config = {"configurable": {"progress_callback": events.append}}
    session.tools()[0].invoke({"q": "a"})
    assert events[-1]["status"] == "failed" and events[-1]["call_id"] == "call-1"


def test_approval_and_call_share_the_same_card_id():
    events = []

    class Gate:
        def request(self, connector, tool, arguments, config, call_id=None):
            events.append(("gate", call_id))
            return "allow"

    session = make_session()
    session.connectors[0]["tools"][0]["approval"] = "ask"
    session.gate = Gate()
    session.config = {"configurable": {"progress_callback": lambda e: events.append(("event", e["call_id"]))}}
    session.tools()[0].invoke({"q": "x"})
    assert events[0] == ("gate", "call-1") and all(call_id == "call-1" for _, call_id in events)


def test_refused_deep_run_reaches_the_model_as_a_tool_message_and_chat_continues():
    def runner(task):
        raise chat_tools.ResearchUnavailable("Your daily Deep Research limit has been reached. Research was not started.")

    model = ScriptedModel([call("research_report", {"task": "x"}), AIMessage(content="Short answer instead.")])
    answer = chat_tools.run_chat_agent(None, "in-depth report on x", model=model, research_runner=runner, allow_auto_research=True)
    assert answer.research is None and answer.text == "Short answer instead."
