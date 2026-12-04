"""No redundant export card when the agent already built the real file itself."""
import pytest

from app.agents.workspace_tools import files_made_since, workspace_snapshot
from app.services import agent_service as svc
from app.services import export_service as ex
from app.services.workspace import Workspace

OWNER, CONV = "owner-x", "conv-x"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    return Workspace(OWNER, CONV)


def test_a_made_file_satisfies_its_export_format():
    assert ex.remaining_export_formats(["csv"], ["products.xlsx"]) == []
    assert ex.remaining_export_formats(["csv"], ["data.CSV"]) == []
    assert ex.remaining_export_formats(["pptx"], ["deck.pptx"]) == []
    assert ex.remaining_export_formats(["docx"], ["a/b/report.docx"]) == []


def test_other_formats_and_unrelated_files_keep_their_card():
    assert ex.remaining_export_formats(["csv"], ["chart.png"]) == ["csv"]
    assert ex.remaining_export_formats(["pdf", "csv"], ["sheet.xlsx"]) == ["pdf"]   # sandbox made Excel, PDF still needs the export
    assert ex.remaining_export_formats(["pptx"], []) == ["pptx"]
    assert ex.remaining_export_formats(["pptx"], None) == ["pptx"]
    assert ex.remaining_export_formats([], ["a.xlsx"]) == []


def test_snapshot_reports_only_new_or_changed_files_and_ignores_uploads(ws):
    ws.write_text("uploads/data.csv", "a,b\n1,2\n")
    ws.write_text("old.txt", "old")
    before = workspace_snapshot(OWNER, CONV)
    assert files_made_since(OWNER, CONV, before) == []
    ws.write_text("products.xlsx", "x")
    ws.write_text("old.txt", "changed content")
    ws.write_text("uploads/other.csv", "u")
    assert files_made_since(OWNER, CONV, before) == ["old.txt", "products.xlsx"]


def test_snapshot_is_empty_when_workspace_tools_are_off(ws, monkeypatch):
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "false")
    assert workspace_snapshot(OWNER, CONV) == {}


def test_response_has_no_export_card_when_the_agent_made_the_file():
    from uuid import uuid4
    query = "ek Excel file banao jisme 5 products ho"
    made = svc._response_from_result(uuid4(), str(uuid4()), query, {"final_response": "done", "created_files": ["products.xlsx"]}, 5)
    assert made.requested_exports == [] and made.export_title is None
    plain = svc._response_from_result(uuid4(), str(uuid4()), query, {"final_response": "| a | b |\n|---|---|\n| 1 | 2 |"}, 5)
    assert plain.requested_exports == ["csv"]


# ── through the real API paths (non-streaming and streaming) ─────────────────────────────────────────────────
import json  # noqa: E402

import app.services.agent_service as agent_service  # noqa: E402
from app.agents import chat_tools  # noqa: E402
from tests.test_api import client, configure_keys  # noqa: E402,F401  (the `client` fixture)

QUERY = "ek Excel file banao jisme 5 products ho"


def _fake_agent(make_file):
    def run(session, message, config, **kw):
        if make_file:
            create = next(spec.tool for spec in kw["extra_tools"] if spec.name == "workspace_create_file")
            assert "saved products.xlsx" in create.invoke({"path": "products.xlsx", "content": "x"}).lower()
        return chat_tools.ChatAnswer(text="Maine file bana di.", sources=[])
    return run


@pytest.fixture
def api(monkeypatch, client, tmp_path):
    configure_keys(monkeypatch)
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    monkeypatch.setenv("SANDBOX_ENABLED", "false")
    monkeypatch.setattr(agent_service, "tools_available", lambda s: True)
    return client


@pytest.mark.parametrize("make_file, expected", [(True, []), (False, ["csv"])])
def test_non_streaming_answer_offers_the_export_card_only_when_the_agent_made_no_file(api, monkeypatch, make_file, expected):
    monkeypatch.setattr(agent_service, "run_chat_agent", _fake_agent(make_file))
    response = api.post("/api/v1/agent", json={"query": QUERY})
    assert response.status_code == 200, response.text
    assert response.json()["requested_exports"] == expected


@pytest.mark.parametrize("make_file, expected", [(True, []), (False, ["csv"])])
def test_streaming_answer_offers_the_export_card_only_when_the_agent_made_no_file(api, monkeypatch, make_file, expected):
    monkeypatch.setattr(agent_service, "run_chat_agent", _fake_agent(make_file))
    response = api.post("/api/v1/agent/stream", json={"query": QUERY})
    assert response.status_code == 200, response.text
    done = [json.loads(block.split("data: ", 1)[1]) for block in response.text.split("\n\n") if block.startswith("event: done")]
    assert done, response.text[-500:]
    assert done[-1]["requested_exports"] == expected
