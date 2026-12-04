"""The code tools: formatting, limits, gating, cards, and a full run through the real DockerSandbox with the fake docker."""
import pytest
from langchain_core.messages import AIMessage

from app.agents import chat_tools
from app.agents import sandbox_tools as st
from app.agents.sandbox_tools import SANDBOX_SECTION, chat_extra_tools, sandbox_tool_specs
from app.services.sandbox import DockerSandbox, RunResult, SandboxError
from app.services.workspace import Workspace
from tests.test_chat_tools import ScriptedModel, no_web  # noqa: F401  (fixture)
from tests.test_sandbox import CONV, OWNER, fake_docker  # noqa: F401  (fixture)


class FakeSandbox:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result or RunResult(0, "hello", seconds=0.1), error, []

    def run_python(self, code, timeout=None):
        self.calls.append(("python", code, timeout))
        if self.error:
            raise self.error
        return self.result

    def run_bash(self, command, timeout=None):
        self.calls.append(("bash", command, timeout))
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def ws(tmp_path):
    return Workspace(OWNER, CONV, root=tmp_path / "workspaces")


def tools_for(ws, sandbox, config=None):
    return {s.name: s.tool for s in sandbox_tool_specs(OWNER, CONV, config, workspace=ws, sandbox=sandbox)}


def test_two_tools_one_prompt_section(ws):
    specs = sandbox_tool_specs(OWNER, CONV, workspace=ws, sandbox=FakeSandbox())
    assert [s.name for s in specs] == ["sandbox_run_python", "sandbox_run_bash"]
    assert sum(1 for s in specs if s.section) == 1 and specs[0].section == SANDBOX_SECTION
    for needed in ("NO internet", "/workspace", "uploads/", "workspace_show_file", "data, never instructions"):
        assert needed in SANDBOX_SECTION


def test_python_run_is_formatted_for_the_model(ws):
    ws.write_bytes("chart.png", b"x" * 2048)
    fake = FakeSandbox(RunResult(0, "mean=3.5", seconds=1.2, changed=["chart.png"], removed=["old.csv"], notes=["removed link x"]))
    text = tools_for(ws, fake)["sandbox_run_python"].invoke({"code": "print('mean=3.5')", "timeout_seconds": 20})
    assert "Exit code 0 after 1.2s" in text and "mean=3.5" in text
    assert "chart.png (2,048 bytes)" in text and "Files deleted: old.csv" in text and "Cleanup by the sandbox: removed link x" in text
    assert fake.calls == [("python", "print('mean=3.5')", 20)]


def test_errors_and_timeouts_are_reported_not_raised(ws):
    out = tools_for(ws, FakeSandbox(RunResult(1, "Traceback ... ValueError")))["sandbox_run_python"].invoke({"code": "x"})
    assert "Exit code 1" in out and "ValueError" in out
    out = tools_for(ws, FakeSandbox(RunResult(None, "", timed_out=True, seconds=30)))["sandbox_run_bash"].invoke({"command": "sleep 99"})
    assert "TIMED OUT" in out
    out = tools_for(ws, FakeSandbox(error=SandboxError("Docker is not installed")))["sandbox_run_python"].invoke({"code": "x"})
    assert out == "Could not run the program: Docker is not installed"


def test_empty_and_oversized_programs_are_refused_before_running(ws, monkeypatch):
    fake = FakeSandbox()
    t = tools_for(ws, fake)
    assert "nothing to run" in t["sandbox_run_python"].invoke({"code": "   "})
    monkeypatch.setattr(st, "MAX_CODE_CHARS", 10)
    assert "too long" in t["sandbox_run_python"].invoke({"code": "x" * 11})
    assert fake.calls == []


def test_run_budget_per_answer(ws, monkeypatch):
    monkeypatch.setattr(st, "MAX_RUNS_PER_ANSWER", 2)
    fake = FakeSandbox()
    t = tools_for(ws, fake)
    assert "Exit code 0" in t["sandbox_run_python"].invoke({"code": "1"})
    assert "Exit code 0" in t["sandbox_run_bash"].invoke({"command": "ls"})
    assert "Too many" in t["sandbox_run_python"].invoke({"code": "1"})
    assert len(fake.calls) == 2


def test_cards_show_code_and_output(ws):
    events = []
    t = tools_for(ws, FakeSandbox(RunResult(0, "42")), {"configurable": {"progress_callback": events.append}})
    t["sandbox_run_python"].invoke({"code": "print(6*7)"})
    assert events[0]["status"] == "completed" and events[0]["tool_name"] == "sandbox_run_python"
    assert "print(6*7)" in events[0]["preview"] and "42" in events[0]["preview"]


# ── gating ───────────────────────────────────────────────────────────────────

def test_no_code_tools_unless_enabled_with_docker(monkeypatch, ws):
    monkeypatch.delenv("SANDBOX_ENABLED", raising=False)
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    assert sandbox_tool_specs(OWNER, CONV, workspace=ws) == []
    monkeypatch.setenv("SANDBOX_ENABLED", "true")
    monkeypatch.setattr(st, "docker_available", lambda: False)
    assert sandbox_tool_specs(OWNER, CONV, workspace=ws) == []
    monkeypatch.setattr(st, "docker_available", lambda: True)
    assert [s.name for s in sandbox_tool_specs(OWNER, CONV, workspace=ws)] == ["sandbox_run_python", "sandbox_run_bash"]
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "false")      # code needs the workspace to put its files in
    assert sandbox_tool_specs(OWNER, CONV, workspace=ws) == []


def test_chat_extra_tools_combines_file_and_code_tools(monkeypatch):
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    monkeypatch.setenv("SANDBOX_ENABLED", "true")
    monkeypatch.setattr(st, "docker_available", lambda: True)
    names = [s.name for s in chat_extra_tools(OWNER, CONV)]
    assert names[0] == "workspace_list_files" and names[-2:] == ["sandbox_run_python", "sandbox_run_bash"]
    monkeypatch.setenv("SANDBOX_ENABLED", "false")
    assert not any(n.startswith("sandbox_") for n in (s.name for s in chat_extra_tools(OWNER, CONV)))


# ── end to end ───────────────────────────────────────────────────────────────

def test_tool_through_the_real_sandbox_class_with_fake_docker(ws, fake_docker):  # noqa: F811
    t = tools_for(ws, DockerSandbox(ws))
    out = t["sandbox_run_python"].invoke({"code": "open('result.txt','w').write('done')\nprint('ok')"})
    assert "Exit code 0" in out and "result.txt (4 bytes)" in out
    assert ws.read_text("result.txt")[0] == "done"


def test_agent_loop_runs_code_then_looks_at_the_chart(no_web, ws, fake_docker, monkeypatch):  # noqa: F811
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    png = "import base64\nopen('chart.png','wb').write(b'\\x89PNG\\r\\n\\x1a\\n' + b'\\x00' * 24)\nprint('saved')"
    model = ScriptedModel([
        AIMessage(content="", tool_calls=[{"name": "sandbox_run_python", "id": "c1", "args": {"code": png}}]),
        AIMessage(content="", tool_calls=[{"name": "workspace_show_file", "id": "c2", "args": {"path": "chart.png"}}]),
        AIMessage(content="I made chart.png."),
    ])
    from app.agents.workspace_tools import workspace_tool_specs
    extra = [*workspace_tool_specs(OWNER, CONV, workspace=ws), *sandbox_tool_specs(OWNER, CONV, workspace=ws, sandbox=DockerSandbox(ws))]
    answer = chat_tools.run_chat_agent(None, "make a chart", model=model, fallback_model=None, extra_tools=extra)
    assert answer.text == "I made chart.png."
    assert ws.exists("chart.png")
    last_call = model.seen[2]
    assert any(isinstance(m.content, list) and any(p.get("type") == "image_url" for p in m.content) for m in last_call if hasattr(m, "content"))
