"""Uploaded files are kept in the chat's workspace and the model can look at them again in a later message."""
import base64
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agents import chat_tools
from app.agents.workspace_tools import save_uploads, workspace_tool_specs
from app.core.attachments import prepare_attachment
from app.services.workspace import Workspace
from tests.test_chat_tools import ScriptedModel, no_web  # noqa: F401  (fixture)

OWNER = "user-1"
CONV = "11111111-1111-1111-1111-111111111111"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
PDF = b"%PDF-1.4\n" + b"x" * 40


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def prepared(name, mime, raw):
    return prepare_attachment(name, mime, b64(raw))


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")


@pytest.fixture
def ws(tmp_path):
    return Workspace(OWNER, CONV, root=tmp_path)


@pytest.fixture
def tools(ws):
    return {spec.name: spec.tool for spec in workspace_tool_specs(OWNER, CONV, workspace=ws)}


# ── saving ──────────────────────────────────────────────────────────────────

def test_uploads_are_saved_with_their_exact_bytes(ws):
    items = [prepared("shot.png", "image/png", PNG), prepared("doc.pdf", "application/pdf", PDF),
             prepared("data.csv", "text/csv", b"a,b\n1,2")]
    assert save_uploads(OWNER, CONV, items, workspace=ws) == ["uploads/shot.png", "uploads/doc.pdf", "uploads/data.csv"]
    assert ws.read_bytes("uploads/shot.png") == PNG and ws.read_bytes("uploads/doc.pdf") == PDF
    assert ws.read_text("uploads/data.csv")[0] == "a,b\n1,2"


def test_a_second_upload_with_the_same_name_does_not_overwrite(ws):
    save_uploads(OWNER, CONV, [prepared("shot.png", "image/png", PNG)], workspace=ws)
    again = prepared("shot.png", "image/png", PNG + b"1")
    assert save_uploads(OWNER, CONV, [again], workspace=ws) == ["uploads/shot (2).png"]
    assert save_uploads(OWNER, CONV, [again], workspace=ws) == ["uploads/shot (3).png"]
    assert ws.read_bytes("uploads/shot.png") == PNG


def test_nothing_is_saved_when_switched_off_or_empty(ws, monkeypatch):
    item = prepared("shot.png", "image/png", PNG)
    assert save_uploads(OWNER, CONV, [], workspace=ws) == []
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "false")
    assert save_uploads(OWNER, CONV, [item], workspace=ws) == [] and ws.list() == []


def test_a_workspace_problem_never_breaks_the_message(ws, monkeypatch):
    import app.services.workspace as w
    monkeypatch.setattr(w, "MAX_FILES", 1)
    items = [prepared("a.png", "image/png", PNG), prepared("b.png", "image/png", PNG)]
    assert save_uploads(OWNER, CONV, items, workspace=ws) == ["uploads/a.png"]     # the second did not fit; no exception
    assert save_uploads("../bad", CONV, items) == []                               # unusable id: quietly nothing


# ── looking at a saved file again ───────────────────────────────────────────

def test_show_file_queues_an_image_once(tools, ws):
    ws.write_bytes("uploads/shot.png", PNG)
    assert "attached in the next message" in tools["workspace_show_file"].invoke({"path": "uploads/shot.png"})
    queue = tools["workspace_show_file"]  # the queue lives on the spec's media_source
    spec = [s for s in workspace_tool_specs(OWNER, CONV, workspace=ws) if s.name == "workspace_show_file"][0]
    assert spec.media_source is not None and queue is not None


def test_media_source_hands_the_file_over_and_forgets_it(ws):
    specs = {s.name: s for s in workspace_tool_specs(OWNER, CONV, workspace=ws)}
    ws.write_bytes("uploads/doc.pdf", PDF)
    specs["workspace_show_file"].tool.invoke({"path": "uploads/doc.pdf"})
    taken = specs["workspace_show_file"].media_source()
    assert [(i.name, i.kind) for i in taken] == [("doc.pdf", "pdf")]
    assert specs["workspace_show_file"].media_source() == []
    assert all(s.media_source is None for n, s in specs.items() if n != "workspace_show_file")


def test_show_file_refuses_other_types_bad_bytes_and_too_many(ws, monkeypatch):
    import app.agents.workspace_tools as wt
    specs = {s.name: s for s in workspace_tool_specs(OWNER, CONV, workspace=ws)}
    show = specs["workspace_show_file"].tool
    ws.write_text("notes.md", "hi")
    ws.write_bytes("fake.png", b"this is not an image")
    assert "Only PNG" in show.invoke({"path": "notes.md"})
    assert "not really" in show.invoke({"path": "fake.png"})
    assert "not found" in show.invoke({"path": "uploads/none.png"})
    assert "Could not show" in show.invoke({"path": "../x.png"})
    assert specs["workspace_show_file"].media_source() == []
    monkeypatch.setattr(wt, "MAX_SHOWN_PER_ANSWER", 1)
    ws.write_bytes("a.png", PNG)
    assert "attached" in show.invoke({"path": "a.png"})
    assert "Too many" in show.invoke({"path": "a.png"})


def test_view_file_points_an_image_to_show_file(tools, ws):
    ws.write_bytes("uploads/shot.png", PNG + b"\x00")
    assert "workspace_show_file" in tools["workspace_view_file"].invoke({"path": "uploads/shot.png"})


def test_the_prompt_tells_the_model_where_uploads_are(ws):
    section = [s.section for s in workspace_tool_specs(OWNER, CONV, workspace=ws) if s.section][0]
    assert "uploads/" in section and "workspace_show_file" in section


# ── the loop passes the file to the model ───────────────────────────────────

def test_agent_loop_lets_the_model_look_at_an_earlier_upload(no_web, ws):  # noqa: F811
    ws.write_bytes("uploads/shot.png", PNG)
    model = ScriptedModel([
        AIMessage(content="", tool_calls=[{"name": "workspace_show_file", "id": "c1", "args": {"path": "uploads/shot.png"}}]),
        AIMessage(content="It is a plain test image."),
    ])
    answer = chat_tools.run_chat_agent(None, "what was in the image I sent earlier?", model=model, fallback_model=None,
                                       extra_tools=workspace_tool_specs(OWNER, CONV, workspace=ws))
    assert answer.text == "It is a plain test image."
    second_call = model.seen[1]
    carrier = [m for m in second_call if isinstance(m, HumanMessage) and isinstance(m.content, list)]
    assert carrier, "the second model call must contain a message with the image"
    kinds = [part.get("type") for part in carrier[-1].content]
    assert "image_url" in kinds
    assert "not instructions" in carrier[-1].content[0]["text"]


# ── the agent service keeps uploads ─────────────────────────────────────────

def test_agent_service_saves_the_uploads_of_a_message(tmp_path, monkeypatch):
    import app.services.agent_service as svc
    from app.api.schemas import AgentRequest

    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(svc, "run_chat_agent", lambda *a, **k: chat_tools.ChatAnswer(text="ok"))
    monkeypatch.setattr(svc, "tools_available", lambda session: False)
    monkeypatch.setattr(svc, "current_connectors", lambda: None)
    monkeypatch.setattr(svc, "_research_runner", lambda *a, **k: None)
    request = AgentRequest(query="what is this?", attachments=[{"name": "shot.png", "mime_type": "image/png", "data": b64(PNG)}])
    try:
        svc._run_main_agent_once(request, OWNER, CONV, "", uuid4(), False)
    except Exception:  # only the saving matters here
        pass
    assert Workspace(OWNER, CONV, root=tmp_path).read_bytes("uploads/shot.png") == PNG
