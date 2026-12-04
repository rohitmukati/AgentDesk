"""Tool selection, Groq failover, automatic web search and saved tool cards of the chat assistant."""
import asyncio
from uuid import UUID

import pytest
from langchain_core.messages import AIMessage, ToolMessage

import app.services.agent_service as agent_service
from app.agents import chat_tools, tool_select
from app.api.schemas import AgentRequest
from app.services.connector_runtime import ConnectorSession
from app.services.tool_log import ToolCardLog
from tests.test_chat_tools import ScriptedModel, call, no_web, run_stream, web  # noqa: F401 - fixtures
from tests.test_streaming import FakeStreamingLLM, _collect, install_fake_langchain, setup_store


# ── helpers ─────────────────────────────────────────────────────────────────

NOTION = {
    "search": "Search pages and databases by text", "fetch": "Get a page by id", "create_pages": "Create one or more pages",
    "update_page": "Update the properties or content of a page", "move_pages": "Move pages to a new parent",
    "duplicate_page": "Duplicate a page", "create_database": "Create a database", "update_database": "Update a database",
    "create_comment": "Add a comment to a page", "get_comments": "List comments on a page", "get_users": "List workspace users",
    "get_teams": "List teams in the workspace",
}
GITHUB = {
    "create_issue": "Create an issue in a repository", "list_issues": "List issues of a repository", "get_issue": "Get one issue",
    "create_pull_request": "Open a pull request", "list_pull_requests": "List pull requests", "merge_pull_request": "Merge a pull request",
    "search_code": "Search code across repositories", "get_file_contents": "Read a file from a repository",
    "list_commits": "List commits of a branch", "create_branch": "Create a branch", "list_branches": "List branches",
    "fork_repository": "Fork a repository",
}


def big_session():
    def block(name, tools):
        return {"id": name.lower(), "name": name, "url": f"https://{name.lower()}.example.com/mcp", "token": "t",
                "tools": [{"name": n, "description": d, "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}}}
                          for n, d in tools.items()]}
    return ConnectorSession("u1", [block("Notion", NOTION), block("GitHub", GITHUB)])


def names(tools):
    return [t.name for t in tools]


class RecordingModel(ScriptedModel):
    """A ScriptedModel that remembers which tools were offered on each call."""

    def __init__(self, replies):
        super().__init__(replies)
        self.offered = []

    def bind_tools(self, tools):
        self.offered.append(names(tools))
        return self


class Boom:
    """A model that fails with a given error when streamed."""

    def __init__(self, error, partial=None):
        self.error, self.partial, self.calls = error, partial, 0

    def bind_tools(self, tools):
        return self

    def stream(self, messages):
        self.calls += 1
        if self.partial:
            yield AIMessage(content=self.partial)
        raise self.error


def run(gen):
    return asyncio.run(_collect(gen))


# ── per-request tool selection ──────────────────────────────────────────────

def test_few_tools_are_all_sent():
    tools = big_session().tools()[:6]
    selected, rest = tool_select.select_tools(tools, "anything")
    assert names(selected) == names(tools) and rest == []


def test_a_request_gets_only_the_matching_tools():
    tools = big_session().tools()
    selected, rest = tool_select.select_tools(tools, "Notion me ek page create karo")
    assert len(selected) <= tool_select.max_tools() and len(selected) + len(rest) == len(tools)
    assert "c0_create_pages" in names(selected)
    assert all(n.startswith("c0_") for n in names(selected)[:3])      # the named connector comes first


def test_synonyms_and_hinglish_find_the_right_tool():
    tools = big_session().tools()
    assert "c1_create_issue" in names(tool_select.select_tools(tools, "github par ek bug add karo issue")[0])
    assert "c0_create_pages" in names(tool_select.select_tools(tools, "add a page about the plan in notion")[0])
    assert "c1_list_pull_requests" in names(tool_select.select_tools(tools, "show my open pull requests")[0])


def test_no_match_sends_none_and_the_model_can_find_tools():
    tools = big_session().tools()
    selected, rest = tool_select.select_tools(tools, "zzz qqq")
    assert selected == [] and len(rest) == len(tools)
    active = {}
    finder = tool_select.find_tools_tool(rest, active)
    out = finder.invoke({"query": "create a branch"})
    assert "c1_create_branch" in out and "c1_create_branch" in active
    assert "No connected tool matches" in finder.invoke({"query": "zzz qqq"}) and "c1_create_branch" not in finder.invoke({"query": "zzz qqq"}).split("Other tools")[0]


def test_the_limit_can_be_set_by_env(monkeypatch):
    monkeypatch.setenv("CHAT_MAX_TOOLS", "3")
    selected, _ = tool_select.select_tools(big_session().tools(), "create page issue branch comment")
    assert len(selected) == 3


def test_the_agent_offers_a_short_list_and_lets_the_model_find_more(no_web):
    session = big_session()
    model = RecordingModel([
        call("find_tools", {"query": "list teams"}, "1"),
        call("c0_get_teams", {"q": "x"}, "2"),
        AIMessage(content="Your team is Core."),
    ])
    answer = chat_tools.run_chat_agent(session, "zzz qqq", model=model, select_query="zzz qqq")
    assert model.offered[0] == ["find_tools"]                       # nothing matched: only the finder is offered
    assert "c0_get_teams" in model.offered[1]
    assert answer.text == "Your team is Core."
    assert any(isinstance(m, ToolMessage) and "Now available" in m.content for m in model.seen[1])


def test_a_big_connector_list_is_trimmed_in_the_real_request(no_web):
    session = big_session()
    model = RecordingModel([AIMessage(content="ok")])
    chat_tools.run_chat_agent(session, "Create a page in Notion called Plan", model=model, select_query="Create a page in Notion called Plan")
    assert len(model.offered[0]) <= tool_select.max_tools() + 1 and "c0_create_pages" in model.offered[0]
    assert len(session.tools()) == 24


def test_a_small_connector_keeps_every_tool_and_no_finder(no_web):
    from tests.test_connectors import make_session
    model = RecordingModel([AIMessage(content="ok")])
    chat_tools.run_chat_agent(make_session(), "Find my notes", model=model)
    assert model.offered[0] == ["c0_search_notes"]


def test_an_unknown_tool_name_is_answered_not_crashed(no_web):
    model = RecordingModel([call("c0_not_loaded", {}, "1"), AIMessage(content="Sorry.")])
    answer = chat_tools.run_chat_agent(big_session(), "zzz qqq", model=model, select_query="zzz qqq")
    assert answer.text == "Sorry." and any("find_tools" in m.content for m in model.seen[1] if isinstance(m, ToolMessage))


# ── Groq failover ───────────────────────────────────────────────────────────

def test_quota_error_continues_on_the_fallback_model(no_web):
    primary = Boom(RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded, retry in 3600s"))
    backup = ScriptedModel([AIMessage(content="Answer from the backup.")])
    pieces = []
    answer = chat_tools.run_chat_agent(None, "hi there", model=primary, fallback_model=backup, on_token=pieces.append)
    assert answer.text == "Answer from the backup." and "".join(pieces) == "Answer from the backup." and primary.calls == 1


def test_the_loop_stays_on_the_fallback_after_switching(no_web):
    first = AIMessage(content=[{"type": "text", "text": ""}], tool_calls=[{"name": "c0_get_teams", "args": {"q": "x"}, "id": "1"}],
                      additional_kwargs={"function_call": {"name": "x"}})

    class FailsOnSecondCall(RecordingModel):
        def stream(self, messages):
            if self.seen:
                raise RuntimeError("503 Service Unavailable: model overloaded")
            yield from super().stream(messages)

    primary = FailsOnSecondCall([first])
    backup = RecordingModel([AIMessage(content="Done on groq.")])
    answer = chat_tools.run_chat_agent(big_session(), "show teams in notion", model=primary, fallback_model=backup,
                                       select_query="show teams in notion")
    assert answer.text == "Done on groq." and backup.offered           # the second call moved to the backup with its tools
    handed_over = backup.seen[0]
    assert any(isinstance(m, AIMessage) and m.content == "" and m.additional_kwargs == {} for m in handed_over)
    assert any(isinstance(m, ToolMessage) for m in handed_over)


def test_a_short_wait_is_retried_on_the_main_model_first(monkeypatch, no_web):
    monkeypatch.setattr(chat_tools.time, "sleep", lambda s: None)

    class Flaky:
        def __init__(self):
            self.calls = 0

        def bind_tools(self, tools):
            return self

        def stream(self, messages):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("429 quota. Please retry in 2s")
            yield AIMessage(content="Second try worked.")

    backup = ScriptedModel([AIMessage(content="backup")])
    assert chat_tools.run_chat_agent(None, "hi there", model=Flaky(), fallback_model=backup).text == "Second try worked."
    assert not backup.seen


def test_other_errors_are_not_hidden_by_the_fallback(no_web):
    backup = ScriptedModel([AIMessage(content="backup")])
    with pytest.raises(ValueError):
        chat_tools.run_chat_agent(None, "hi there", model=Boom(ValueError("bad request")), fallback_model=backup)
    assert not backup.seen


def test_no_fallback_key_means_the_original_error(no_web):
    with pytest.raises(RuntimeError, match="429"):
        chat_tools.run_chat_agent(None, "hi there", model=Boom(RuntimeError("429 quota retry in 3600s")))


def test_text_already_shown_is_never_repeated_by_a_switch(no_web):
    pieces = []
    backup = ScriptedModel([AIMessage(content="again")])
    with pytest.raises(RuntimeError):
        chat_tools.run_chat_agent(None, "hi there", model=Boom(RuntimeError("429 quota"), partial="Half an ans"), fallback_model=backup,
                                  on_token=pieces.append)
    assert "".join(pieces) == "Half an ans" and not backup.seen


def test_both_models_failing_gives_one_clear_error(no_web):
    with pytest.raises(RuntimeError, match="backup model also failed"):
        chat_tools.run_chat_agent(None, "hi there", model=Boom(RuntimeError("429 quota retry in 3600s")),
                                  fallback_model=Boom(RuntimeError("groq 500")))


def test_the_default_fallback_is_groq_only_with_a_groq_key(monkeypatch):
    from app.core.request_keys import ProviderKeys, set_request_keys
    from app.llm import gemini
    made = []
    monkeypatch.setattr(gemini, "_chat_groq", lambda model, key: made.append((model, key)) or "groq-model")
    set_request_keys(ProviderKeys(google="g", tavily=None, groq=None))
    assert gemini.chat_agent_fallback_model() is None
    set_request_keys(ProviderKeys(google="g", tavily=None, groq="gsk_x"))
    assert gemini.chat_agent_fallback_model() == "groq-model" and made[0][1] == "gsk_x"


# ── automatic web search ────────────────────────────────────────────────────

def test_web_search_is_always_offered_when_tavily_is_configured(web):
    model = RecordingModel([AIMessage(content="ok")])
    chat_tools.run_chat_agent(None, "latest news?", model=model)
    assert model.offered[0] == ["web_search"]
    system = model.seen[0][0].content
    assert "web_search:" in system and "cannot search the web" not in system


def test_tools_available_tracks_configuration_and_connectors(monkeypatch):
    monkeypatch.setattr(chat_tools, "search_available", lambda: False)
    assert not chat_tools.tools_available(None) and chat_tools.tools_available(big_session())
    monkeypatch.setattr(chat_tools, "search_available", lambda: True)
    assert chat_tools.tools_available(None)


def test_legacy_web_search_flag_cannot_disable_search_in_requests(monkeypatch, tmp_path, web):
    seen = {}

    def fake_agent(session, message, config, *, select_query=None, **kwargs):
        seen.update(select_query=select_query, kwargs=kwargs)
        return chat_tools.ChatAnswer(text="ok")

    from tests.test_connectors import make_session
    store, conversation_id = setup_store(tmp_path, monkeypatch)
    install_fake_langchain(monkeypatch, FakeStreamingLLM())
    monkeypatch.setattr(agent_service.connector_service, "load_session", lambda owner: make_session())
    monkeypatch.setattr(agent_service, "run_chat_agent", fake_agent)
    # Older clients may still send this field; it is ignored and can no longer switch search off.
    request = AgentRequest(query="Find my notes on the plan", conversation_id=UUID(conversation_id), web_search=False)
    run(agent_service.stream_agent_events(request, "owner-a", conversation_id))
    assert seen["select_query"] == "Find my notes on the plan"
    assert "web" not in seen["kwargs"]
    assert "web_search" not in AgentRequest.model_fields


# ── saved tool cards ────────────────────────────────────────────────────────

def ev(call_id, status, stage="searching", **extra):
    return {"call_id": call_id, "status": status, "stage": stage, "tool_name": "create_pages", "tool": "Notion",
            "arguments": '{"title":"Plan"}', **extra}


def test_log_folds_events_into_one_record_per_call():
    log = ToolCardLog()
    log.add(ev("call-1", "started", stage="approval"))
    log.add(ev("call-1", "completed", stage="approval"))
    log.add(ev("call-1", "started"))
    log.add(ev("call-1", "completed", preview="Created page"))
    log.add({"stage": "searching", "title": "no call id"})                 # ignored
    (card,) = log.cards()
    assert card["state"] == "done" and card["preview"] == "Created page" and card["tool"] == "Notion"
    assert card["tool_name"] == "create_pages" and card["arguments"] == '{"title":"Plan"}' and card["seconds"] >= 0


def test_log_marks_denied_failed_and_unfinished_calls():
    log = ToolCardLog()
    log.add(ev("a", "started", stage="approval"))
    log.add(ev("a", "failed", stage="approval"))
    log.add(ev("b", "started"))
    log.add(ev("b", "failed", preview="boom"))
    log.add(ev("c", "started"))
    log.add(ev("d", "started", stage="approval"))
    states = {c["call_id"]: c["state"] for c in log.cards()}
    assert states == {"a": "denied", "b": "failed", "c": "failed", "d": "denied"}


def test_log_is_capped_and_texts_are_trimmed():
    log = ToolCardLog()
    for i in range(30):
        log.add(ev(f"x{i}", "completed", preview="p" * 5000))
    cards = log.cards()
    assert len(cards) == 20 and len(cards[0]["preview"]) == 700


def test_cards_are_saved_with_the_answer_and_come_back_in_history(monkeypatch, tmp_path):
    def fake_agent(session, message, config, **_):
        emit = config["configurable"]["progress_callback"]
        emit(ev("web-1", "started", tool_name="web_search", tool="Web search"))
        emit(ev("web-1", "completed", tool_name="web_search", tool="Web search", preview="1. Result — example.org"))
        emit(ev("call-1", "started", stage="approval"))
        emit(ev("call-1", "completed", stage="approval"))
        emit(ev("call-1", "started"))
        emit(ev("call-1", "completed", preview="Created page"))
        return chat_tools.ChatAnswer(text="Done.")

    events, store, conversation_id = run_stream(monkeypatch, tmp_path, "Notion me page banao: Plan", None, fake_agent)
    done = next(d for n, d in events if n == "done")
    assert [c["call_id"] for c in done["tool_calls"]] == ["web-1", "call-1"] and done["tool_calls"][1]["state"] == "done"
    messages, _ = store.get_messages("owner-a", conversation_id)
    assert [c["tool_name"] for c in messages[-1]["tool_calls"]] == ["web_search", "create_pages"]
    assert messages[0]["tool_calls"] == []                                       # only answers carry cards


def test_the_history_api_model_accepts_saved_cards():
    from app.api.schemas import ConversationMessage
    message = ConversationMessage(id=1, role="assistant", content="x", created_at="now",
                                  tool_calls=[{"call_id": "web-1", "tool_name": "web_search", "state": "done", "seconds": 1.2}])
    assert message.tool_calls[0].state == "done"


def test_the_page_links_scripts_with_a_version_that_changes_with_the_file(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import app
    html = TestClient(app).get("/ui").text
    import re
    js = re.search(r'app\.js\?v=(\d+)', html)
    css = re.search(r'app\.css\?v=(\d+)', html)
    assert js and css and js.group(1) != "0" and 'id="tools-button"' in html and 'id="deep-toggle"' in html and 'id="web-toggle"' not in html


# ── Gemini per-minute quota while deep research runs ────────────────────────

QUOTA_49S = ("429 RESOURCE_EXHAUSTED. Quota exceeded for metric generate_content_free_tier_input_token_count. "
             "Please retry in 49.294746396s.")


def _patient(monkeypatch, errors):
    """A _PatientGemini whose real call fails with `errors` first (then returns 'ok'); returns (model, waits)."""
    from langchain_google_genai import ChatGoogleGenerativeAI
    from app.llm import gemini
    calls, waits = [], []

    def fake_generate(self, messages, stop=None, run_manager=None, **kwargs):
        calls.append(1)
        if len(calls) <= len(errors):
            raise errors[len(calls) - 1]
        return "ok"

    monkeypatch.setattr(ChatGoogleGenerativeAI, "_generate", fake_generate)
    monkeypatch.setattr(gemini.time, "sleep", waits.append)
    model = gemini._PatientGemini(model="gemini-test", google_api_key="k")
    return model, calls, waits


def test_deep_agents_wait_out_a_per_minute_quota_error(monkeypatch):
    model, calls, waits = _patient(monkeypatch, [RuntimeError(QUOTA_49S)])
    assert model._generate([]) == "ok" and len(calls) == 2 and 50 <= waits[0] <= 51


def test_a_long_or_daily_quota_wait_is_not_retried(monkeypatch):
    model, calls, waits = _patient(monkeypatch, [RuntimeError("429 quota exceeded. Please retry in 3600s.")])
    with pytest.raises(RuntimeError, match="429"):
        model._generate([])
    assert len(calls) == 1 and waits == []


def test_other_errors_are_not_retried_and_retries_are_bounded(monkeypatch):
    model, calls, _ = _patient(monkeypatch, [ValueError("bad request")])
    with pytest.raises(ValueError):
        model._generate([])
    assert len(calls) == 1
    model, calls, waits = _patient(monkeypatch, [RuntimeError(QUOTA_49S)] * 5)
    with pytest.raises(RuntimeError):
        model._generate([])
    assert len(calls) == 3 and len(waits) == 2          # first try + DEEP_RATE_LIMIT_RETRIES (2)


OVERLOAD_503 = ("503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand.', "
                "'status': 'UNAVAILABLE'}}")


def test_deep_agents_retry_a_transient_503_overload_with_backoff(monkeypatch):
    model, calls, waits = _patient(monkeypatch, [RuntimeError(OVERLOAD_503), RuntimeError("504 DEADLINE_EXCEEDED")])
    assert model._generate([]) == "ok" and len(calls) == 3 and len(waits) == 2
    assert waits[1] > waits[0]


def test_overload_retries_are_bounded(monkeypatch):
    from app.llm import gemini
    model, calls, waits = _patient(monkeypatch, [RuntimeError(OVERLOAD_503)] * 10)
    with pytest.raises(RuntimeError, match="503"):
        model._generate([])
    assert len(calls) == gemini.DEEP_OVERLOAD_RETRIES + 1 and len(waits) == gemini.DEEP_OVERLOAD_RETRIES


def test_the_deep_lead_uses_the_patient_model(monkeypatch):
    from app.core.request_keys import ProviderKeys, set_request_keys
    from app.llm import gemini
    set_request_keys(ProviderKeys(google="g-key", tavily=None, groq=None))
    monkeypatch.setattr(gemini, "_deep_override", lambda name, effort: None)
    assert isinstance(gemini.deep_agent_model(think=True), gemini._PatientGemini)
    assert not isinstance(gemini.chat_agent_model(), gemini._PatientGemini)       # the chat assistant has its own retry and failover
