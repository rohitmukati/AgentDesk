"""delegate: one tool that hands a big part of the work to a helper run of the same loop and returns only its short report."""
import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.agents import chat_tools
from app.agents import delegate_tools as dt
from app.agents.research.progress import RunCancelled
from app.agents.sandbox_tools import chat_extra_tools, worker_tools
from tests.test_chat_tools import ScriptedModel, call, no_web  # noqa: F401  (fixture)

OWNER, CONV = "owner-d", "conv-d"


@pytest.fixture(autouse=True)
def on(monkeypatch, tmp_path, no_web):
    monkeypatch.setenv("DELEGATE_ENABLED", "true")
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("SANDBOX_ENABLED", "false")
    monkeypatch.setenv("SKILLS_ENABLED", "false")
    for name in ("DELEGATE_MAX_ROUNDS", "DELEGATE_MAX_PER_ANSWER", "DELEGATE_MAX_REPORT_CHARS"):
        monkeypatch.delenv(name, raising=False)


def say(text):
    return AIMessage(content=text)


class RecordingModel(ScriptedModel):
    def bind_tools(self, tools):
        self.tool_names = [tool.name for tool in tools]
        return self


def delegate(model, config=None):
    specs = dt.delegate_tool_specs(OWNER, CONV, config, model=model)
    assert [spec.name for spec in specs] == ["delegate"]
    return specs[0].tool


# ── switches ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_off_by_default_and_needs_the_workspace_tools(monkeypatch):
    monkeypatch.delenv("DELEGATE_ENABLED")
    assert dt.delegate_tool_specs(OWNER, CONV) == []
    monkeypatch.setenv("DELEGATE_ENABLED", "true")
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "false")
    assert dt.delegate_tool_specs(OWNER, CONV) == []
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    spec = dt.delegate_tool_specs(OWNER, CONV)[0]
    assert "at most 3 times" in spec.section and "3 or more big independent parts" in spec.section


def test_delegate_joins_the_chat_tools_but_a_helper_can_never_delegate_again():
    assert "delegate" in [spec.name for spec in chat_extra_tools(OWNER, CONV)]
    assert "delegate" not in [spec.name for spec in worker_tools(OWNER, CONV)]


# ── the helper run ────────────────────────────────────────────────────────────────────────────────────────────
def test_the_helper_gets_only_the_task_and_the_worker_tools():
    helper = RecordingModel([say("Done: 3 topics covered.")])
    out = delegate(helper).invoke({"task": "Research three topics", "context": "Use Hindi. Topic list: A, B, C."})
    assert out.startswith("Report of helper 1:") and "Done: 3 topics covered." in out
    assert "workspace_create_file" in helper.tool_names and "delegate" not in helper.tool_names
    assert not any("research" in name or name.startswith("c0_") for name in helper.tool_names)   # no deep research, no connectors
    system, user = helper.seen[0]
    assert "Task:\nResearch three topics" in user.content and "Context from the lead assistant:\nUse Hindi. Topic list: A, B, C." in user.content
    assert "under 250 words" in user.content


def test_files_the_helper_made_are_named_in_the_report():
    helper = ScriptedModel([call("workspace_create_file", {"path": "notes.md", "content": "# Notes"}), say("Wrote the notes.")])
    out = delegate(helper).invoke({"task": "Write notes"})
    assert "Wrote the notes." in out and "Files the helper created or changed: notes.md." in out


def test_a_long_report_is_cut(monkeypatch):
    monkeypatch.setenv("DELEGATE_MAX_REPORT_CHARS", "500")
    out = delegate(ScriptedModel([say("x" * 1000)])).invoke({"task": "t"})
    assert out.endswith("…[report cut]") and len(out) < 650


def test_the_helper_has_its_own_round_budget_and_usage_label(monkeypatch):
    monkeypatch.setenv("DELEGATE_MAX_ROUNDS", "2")
    labels = []
    from contextlib import contextmanager

    @contextmanager
    def fake_usage_step(label):
        labels.append(label)
        yield

    monkeypatch.setattr(chat_tools, "usage_step", fake_usage_step)
    helper = ScriptedModel([call("workspace_list_files", {})])   # never stops asking for tools
    out = delegate(helper).invoke({"task": "loop forever"})
    assert len(helper.seen) == 3                       # 2 rounds with tools + the closing call without tools
    assert "without writing a report" in out and labels == ["delegate"]


def test_empty_task_does_not_start_a_helper():
    helper = ScriptedModel([say("never")])
    assert "task is empty" in delegate(helper).invoke({"task": "  "})
    assert helper.seen == []


def test_delegations_per_answer_are_limited(monkeypatch):
    monkeypatch.setenv("DELEGATE_MAX_PER_ANSWER", "2")
    tool = delegate(ScriptedModel([say("ok")]))
    assert "Report of helper 1" in tool.invoke({"task": "a"}) and "Report of helper 2" in tool.invoke({"task": "b"})
    assert "already delegated 2 times" in tool.invoke({"task": "c"})


def test_a_failing_helper_returns_a_message_not_an_exception():
    class Broken(ScriptedModel):
        def stream(self, messages):
            raise RuntimeError("boom")
            yield

    events = []
    out = delegate(Broken([say("x")]), {"configurable": {"progress_callback": events.append}}).invoke({"task": "t"})
    assert out.startswith("The helper failed (boom)")
    assert [(e["id"], e["status"]) for e in events if e["id"] == "delegate-1"] == [("delegate-1", "started"), ("delegate-1", "failed")]


# ── cards and Stop ────────────────────────────────────────────────────────────────────────────────────────────
def test_cards_of_the_helper_are_prefixed_and_never_overwrite_the_main_agents_cards():
    events = []
    helper = ScriptedModel([call("workspace_list_files", {}), say("Listed.")])
    delegate(helper, {"configurable": {"progress_callback": events.append}}).invoke({"task": "List the files please"})
    own = [e for e in events if e["id"] == "delegate-1"]
    assert [e["status"] for e in own] == ["started", "completed"] and own[0]["title"] == "Delegate · List the files please"
    assert own[0]["tool"] == "Delegate" and own[0]["tool_name"] == "delegate"
    inner = [e for e in events if e["id"].startswith("delegate-1-")]
    assert inner and all(e["title"].startswith("Helper 1 · ") for e in inner)
    assert all(e.get("call_id", "delegate-1-").startswith("delegate-1") for e in events)


def test_stop_button_ends_the_helper():
    def cancel(event):
        raise RunCancelled()

    helper = ScriptedModel([say("never")])
    with pytest.raises(RunCancelled):
        delegate(helper, {"configurable": {"progress_callback": cancel}}).invoke({"task": "t"})
    assert helper.seen == []

    def cancel_inside(event):
        if event["id"].startswith("delegate-1-"):
            raise RunCancelled()

    helper = ScriptedModel([call("workspace_list_files", {}), say("never reached")])
    with pytest.raises(RunCancelled):
        delegate(helper, {"configurable": {"progress_callback": cancel_inside}}).invoke({"task": "t"})
    assert len(helper.seen) == 1


# ── inside the real main loop ─────────────────────────────────────────────────────────────────────────────────
def test_the_main_loop_delegates_and_answers_with_the_report_only():
    helper = ScriptedModel([call("workspace_create_file", {"path": "a.txt", "content": "A"}), say("Helper report: made a.txt")])
    main = ScriptedModel([call("delegate", {"task": "Make a.txt", "context": "plain text"}), say("Final answer for the user.")])
    specs = dt.delegate_tool_specs(OWNER, CONV, model=helper)
    answer = chat_tools.run_chat_agent(None, "big job", None, model=main, extra_tools=specs)
    assert answer.text == "Final answer for the user."
    tool_message = next(m for m in main.seen[1] if isinstance(m, ToolMessage))
    assert "Helper report: made a.txt" in tool_message.content and "a.txt" in tool_message.content
    assert "workspace_create_file" not in tool_message.content.split("Files the helper")[0]   # the helper's own tool traffic stays out
    assert "delegate" in main.seen[0][0].content           # the main agent's prompt explains when to delegate


# ── the helpers' sources reach the answer ─────────────────────────────────────────────────────────────────────
from app.agents.tool_registry import ToolRegistry, ToolSpec  # noqa: E402
from tests.test_chat_tools import web  # noqa: E402,F401  (fixture: scripted web search with two results)

NEWS, ANALYSIS = "https://news.example.org/a", "https://other.example.com/b"


def test_registry_collects_the_sources_of_its_tools_and_ignores_bad_items():
    from langchain_core.tools import StructuredTool
    registry = ToolRegistry()
    registry.register(ToolSpec(StructuredTool.from_function(lambda: "x", name="one", description="d"),
                               sources_source=lambda: [{"title": "A", "url": "https://a.example/1"}, {"title": "no url"}, "junk"]))
    registry.register(ToolSpec(StructuredTool.from_function(lambda: "y", name="two", description="d")))
    assert registry.collected_sources() == [{"title": "A", "url": "https://a.example/1"}]


def test_helper_sources_are_listed_under_its_report_and_added_to_the_answers_sources(web):
    helper = ScriptedModel([call("web_search", {"query": "python features"}), say("Python has new features.")])
    main = ScriptedModel([call("delegate", {"task": "Research Python"}), say(f"Short answer, see {NEWS} for details.")])
    answer = chat_tools.run_chat_agent(None, "big job", None, model=main, extra_tools=dt.delegate_tool_specs(OWNER, CONV, model=helper))
    report = next(m for m in main.seen[1] if isinstance(m, ToolMessage)).content
    assert "Sources the helper used:" in report and f"— {NEWS}" in report and f"— {ANALYSIS}" in report
    assert [item["url"] for item in answer.sources] == [NEWS, ANALYSIS]
    assert NEWS in answer.text                         # a link the helper really found is kept in the final answer


def test_a_link_nobody_found_is_still_removed_when_only_a_helper_searched(web):
    helper = ScriptedModel([call("web_search", {"query": "x"}), say("done")])
    main = ScriptedModel([call("delegate", {"task": "Research"}), say("Read https://made-up.example/page and " + NEWS)])
    answer = chat_tools.run_chat_agent(None, "job", None, model=main, extra_tools=dt.delegate_tool_specs(OWNER, CONV, model=helper))
    assert "made-up.example" not in answer.text and NEWS in answer.text


def test_two_helpers_that_found_the_same_page_list_it_once_and_the_main_own_search_comes_first(web):
    helper = ScriptedModel([call("web_search", {"query": "x"}), say("r1"), call("web_search", {"query": "y"}), say("r2")])
    main = ScriptedModel([call("web_search", {"query": "own"}), call("delegate", {"task": "one"}, "2"), call("delegate", {"task": "two"}, "3"), say("ok")])
    answer = chat_tools.run_chat_agent(None, "job", None, model=main, extra_tools=dt.delegate_tool_specs(OWNER, CONV, model=helper))
    assert [item["url"] for item in answer.sources] == [NEWS, ANALYSIS]    # no duplicates; own search results stay first


def test_a_helper_without_web_search_adds_no_sources():
    out = delegate(ScriptedModel([say("no web needed")])).invoke({"task": "t"})
    assert "Sources the helper used" not in out
