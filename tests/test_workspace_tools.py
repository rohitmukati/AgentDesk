"""Workspace file tools: the tools themselves, their registration, and the agent loop using them."""
import pytest
from langchain_core.messages import AIMessage

from app.agents import chat_tools
from app.agents.workspace_tools import WORKSPACE_SECTION, workspace_tool_specs, workspace_tools_enabled
from app.services.workspace import Workspace
from tests.test_chat_tools import ScriptedModel, no_web, web  # noqa: F401  (fixtures)

OWNER = "user-1"
CONV = "11111111-1111-1111-1111-111111111111"


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")


@pytest.fixture
def ws(tmp_path):
    return Workspace(OWNER, CONV, root=tmp_path)


@pytest.fixture
def tools(ws):
    return {spec.name: spec.tool for spec in workspace_tool_specs(OWNER, CONV, workspace=ws)}


def test_switch_defaults_to_off_and_gives_no_tools(monkeypatch):
    monkeypatch.delenv("WORKSPACE_TOOLS_ENABLED")
    assert workspace_tools_enabled() is False and workspace_tool_specs(OWNER, CONV) == []
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    assert workspace_tools_enabled() is True


def test_unusable_ids_give_no_tools_instead_of_an_error():
    assert workspace_tool_specs("../x", CONV) == [] and workspace_tool_specs(OWNER, "") == []


def test_five_tools_with_one_shared_prompt_section(ws):
    specs = workspace_tool_specs(OWNER, CONV, workspace=ws)
    assert [s.name for s in specs] == ["workspace_list_files", "workspace_view_file", "workspace_create_file", "workspace_edit_file",
                                       "workspace_show_file"]
    assert sum(1 for s in specs if s.section) == 1 and {s.section_key for s in specs} == {"workspace"}


def test_create_view_list_edit_roundtrip(tools, ws):
    assert "no files" in tools["workspace_list_files"].invoke({}).lower()
    assert "Saved index.html" in tools["workspace_create_file"].invoke({"path": "index.html", "content": "<h1>Hi</h1>"})
    assert ws.read_text("index.html")[0] == "<h1>Hi</h1>"
    assert "index.html" in tools["workspace_list_files"].invoke({})
    assert "<h1>Hi</h1>" in tools["workspace_view_file"].invoke({"path": "index.html"})
    assert "Edited" in tools["workspace_edit_file"].invoke({"path": "index.html", "old_str": "Hi", "new_str": "Hello"})
    assert ws.read_text("index.html")[0] == "<h1>Hello</h1>"


def test_create_does_not_overwrite_unless_asked(tools, ws):
    tools["workspace_create_file"].invoke({"path": "a.txt", "content": "one"})
    refused = tools["workspace_create_file"].invoke({"path": "a.txt", "content": "two"})
    assert "already exists" in refused and ws.read_text("a.txt")[0] == "one"
    tools["workspace_create_file"].invoke({"path": "a.txt", "content": "two", "overwrite": True})
    assert ws.read_text("a.txt")[0] == "two"


def test_edit_needs_exactly_one_match(tools, ws):
    ws.write_text("a.txt", "x x y")
    assert "2 times" in tools["workspace_edit_file"].invoke({"path": "a.txt", "old_str": "x", "new_str": "z"})
    assert "not found" in tools["workspace_edit_file"].invoke({"path": "a.txt", "old_str": "q", "new_str": "z"})
    assert "empty" in tools["workspace_edit_file"].invoke({"path": "a.txt", "old_str": "", "new_str": "z"})
    assert "Could not edit" in tools["workspace_edit_file"].invoke({"path": "missing.txt", "old_str": "a", "new_str": "b"})
    assert ws.read_text("a.txt")[0] == "x x y"            # nothing changed by the failed edits


def test_bad_paths_become_a_message_for_the_model_not_an_exception(tools):
    for path in ("../escape.txt", "/etc/passwd", ".env"):
        assert "Could not create" in tools["workspace_create_file"].invoke({"path": path, "content": "x"})
    assert "Could not read" in tools["workspace_view_file"].invoke({"path": "../x"})


def test_write_budget_per_answer(ws, monkeypatch):
    import app.agents.workspace_tools as wt
    monkeypatch.setattr(wt, "MAX_FILE_WRITES_PER_ANSWER", 2)
    t = {spec.name: spec.tool for spec in workspace_tool_specs(OWNER, CONV, workspace=ws)}
    assert "Saved" in t["workspace_create_file"].invoke({"path": "a", "content": "1"})
    assert "Saved" in t["workspace_create_file"].invoke({"path": "b", "content": "2"})
    assert "Too many" in t["workspace_create_file"].invoke({"path": "c", "content": "3"})


def test_tools_show_activity_cards(ws):
    events = []
    config = {"configurable": {"progress_callback": events.append}}
    t = {s.name: s.tool for s in workspace_tool_specs(OWNER, CONV, config, workspace=ws)}
    t["workspace_create_file"].invoke({"path": "a.md", "content": "hello"})
    t["workspace_create_file"].invoke({"path": "../bad", "content": "x"})
    assert [e["status"] for e in events] == ["completed", "failed"]
    assert events[0]["preview"] == "hello" and events[0]["tool_name"] == "workspace_create_file"
    assert events[0]["id"] != events[1]["id"]


def test_agent_loop_creates_a_file_and_the_prompt_mentions_the_tools(no_web, ws):  # noqa: F811
    model = ScriptedModel([
        AIMessage(content="", tool_calls=[{"name": "workspace_create_file", "id": "c1",
                                           "args": {"path": "site/index.html", "content": "<p>x</p>"}}]),
        AIMessage(content="I saved site/index.html."),
    ])
    answer = chat_tools.run_chat_agent(None, "make a page", model=model, fallback_model=None,
                                       extra_tools=workspace_tool_specs(OWNER, CONV, workspace=ws))
    assert answer.text == "I saved site/index.html."
    assert ws.read_text("site/index.html")[0] == "<p>x</p>"
    system_text = model.seen[0][0].content
    assert WORKSPACE_SECTION.strip() in system_text


# ── wiring in the agent service ─────────────────────────────────────────────

def _drive_once(monkeypatch):
    """Run the non-streaming agent with the loop stubbed; returns the kwargs the loop was called with (or None)."""
    from uuid import uuid4

    import app.services.agent_service as svc
    from app.api.schemas import AgentRequest

    seen = {}

    def fake_loop(session, message, config=None, **kwargs):
        seen.update(kwargs)
        return chat_tools.ChatAnswer(text="ok")

    monkeypatch.setattr(svc, "run_chat_agent", fake_loop)
    monkeypatch.setattr(svc, "tools_available", lambda session: False)    # no web search, no connectors
    monkeypatch.setattr(svc, "current_connectors", lambda: None)
    monkeypatch.setattr(svc, "_research_runner", lambda *a, **k: None)
    try:
        svc._run_main_agent_once(AgentRequest(query="build me a landing page"), OWNER, CONV, "", uuid4(), False)
    except Exception:  # the stub is not a full run; only the loop call matters here
        pass
    return seen


def test_agent_service_gives_the_loop_the_file_tools_when_enabled(monkeypatch):
    seen = _drive_once(monkeypatch)
    assert [s.name for s in seen["extra_tools"]][:1] == ["workspace_list_files"]


def test_agent_service_skips_the_loop_when_nothing_is_enabled(monkeypatch):
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "false")
    import app.services.agent_service as svc
    called = {}
    monkeypatch.setattr(svc, "run_chat_agent", lambda *a, **k: called.setdefault("loop", True))
    monkeypatch.setattr(svc, "tools_available", lambda session: False)
    monkeypatch.setattr(svc, "current_connectors", lambda: None)
    monkeypatch.setattr(svc, "_research_runner", lambda *a, **k: None)
    from uuid import uuid4
    from app.api.schemas import AgentRequest
    try:
        svc._run_main_agent_once(AgentRequest(query="build me a landing page"), OWNER, CONV, "", uuid4(), False)
    except Exception:
        pass
    assert "loop" not in called
