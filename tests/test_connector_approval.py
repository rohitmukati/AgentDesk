import threading
import time
from uuid import uuid4

import pytest

from app.services import connector_approval as ap, connector_service as svc
from tests.test_connectors import db, fake_factory, make_session  # noqa: F401
from tests.test_mcp_guard_and_client import PUBLIC  # noqa: F401


@pytest.fixture()
def gate_env(db, monkeypatch):
    created = svc.create_connector("u1", "Notes", "https://mcp.example.com/mcp", "tok-12345678")
    svc.test_connector("u1", created["id"], client_factory=fake_factory([]))
    svc.update_connector("u1", created["id"], tool_overrides={"delete_note": True})
    return db, created


def answer_later(db, decision, delay=0.05):
    def run():
        for _ in range(100):
            time.sleep(delay)
            pending = [r for r in db.tables.get("mcp_approvals", []) if r.get("status") == "pending"]
            if pending:
                ap.decide("u1", pending[0]["id"], decision)
                return
    threading.Thread(target=run, daemon=True).start()


def connector(created):
    return {"id": created["id"], "name": "Notes"}


def test_policy_read_only_runs_free_and_write_tools_ask(gate_env):
    _, created = gate_env
    tools = {t["name"]: t["approval"] for t in svc.list_connectors("u1")[0]["tools"]}
    assert tools == {"search_notes": "none", "delete_note": "ask"}


@pytest.mark.parametrize("decision,expected", [("allow", "allow"), ("always", "always"), ("deny", "deny")])
def test_gate_waits_for_the_users_answer(gate_env, decision, expected):
    db, created = gate_env
    events = []
    gate = ap.ApprovalGate("u1", poll_seconds=0.02)
    answer_later(db, decision)
    out = gate.request(connector(created), {"name": "delete_note"}, {"id": 7}, {"configurable": {"progress_callback": events.append}})
    assert out == expected
    assert events[0]["approval_id"] and events[0]["stage"] == "approval" and '"id": 7' in events[0]["detail"]
    assert events[-1]["status"] == ("failed" if expected == "deny" else "completed")
    stored = svc.list_connectors("u1")[0]["tools"]
    assert {t["name"]: t["approval"] for t in stored}["delete_note"] == ("always" if expected == "always" else "ask")


def test_no_answer_counts_as_deny(gate_env, monkeypatch):
    db, created = gate_env
    monkeypatch.setenv("MCP_APPROVAL_TIMEOUT_SECONDS", "5")
    monkeypatch.setattr(ap, "timeout_seconds", lambda: 0.1)
    out = ap.ApprovalGate("u1", poll_seconds=0.02).request(connector(created), {"name": "delete_note"}, {}, None)
    assert out == "deny" and [r["status"] for r in db.tables["mcp_approvals"]] == ["expired"]


def test_only_the_owner_can_answer_and_only_once(gate_env):
    db, created = gate_env
    row = {"id": str(uuid4()), "owner_id": "u1", "tool": "t", "status": "pending"}
    db.tables.setdefault("mcp_approvals", []).append(row)
    with pytest.raises(svc.ConnectorError):
        ap.decide("u2", row["id"], "allow")
    assert ap.decide("u1", row["id"], "allow") == "allowed"
    with pytest.raises(svc.ConnectorError):
        ap.decide("u1", row["id"], "deny")
    with pytest.raises(svc.ConnectorError):
        ap.decide("u1", row["id"], "maybe")


def test_resetting_a_tool_clears_always_allow(gate_env):
    _, created = gate_env
    svc.set_tool_always("u1", created["id"], "delete_note")
    assert {t["name"]: t["approval"] for t in svc.list_connectors("u1")[0]["tools"]}["delete_note"] == "always"
    svc.update_connector("u1", created["id"], tool_overrides={"delete_note": False})
    svc.update_connector("u1", created["id"], tool_overrides={"delete_note": True})
    assert {t["name"]: t["approval"] for t in svc.list_connectors("u1")[0]["tools"]}["delete_note"] == "ask"


def write_session(gate=None):
    session = make_session()
    session.connectors[0]["tools"][0]["approval"] = "ask"
    session.gate = gate
    return session


def test_runtime_without_a_gate_skips_write_tools():
    session = write_session()
    out = session.tools()[0].invoke({"q": "x"})
    assert "needs your approval" in out and session.batches == [] and session.calls == 0


class StubGate:
    def __init__(self, answer): self.answer, self.asked = answer, []
    def request(self, connector, tool, arguments, config, call_id=None): self.asked.append((tool["name"], arguments)); return self.answer


def test_runtime_honours_the_decision():
    denied = write_session(StubGate("deny"))
    assert "did not approve" in denied.tools()[0].invoke({"q": "x"}) and denied.batches == []
    allowed = write_session(StubGate("allow"))
    assert "found 2 notes" in allowed.tools()[0].invoke({"q": "x"}) and allowed.gate.asked == [("search_notes", {"q": "x"})]
    always = write_session(StubGate("always"))
    always.tools()[0].invoke({"q": "x"})
    assert always.connectors[0]["tools"][0]["approval"] == "always"


def test_approval_route(monkeypatch, db):
    from fastapi.testclient import TestClient
    import app.api.routes as api_routes
    import app.main as api
    import app.core.jwt as jwt_service
    secret = "test-only-signing-secret-at-least-32-bytes-long"
    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", secret)
    monkeypatch.setattr(api_routes, "JWT_SECRET_KEY", secret)
    monkeypatch.setattr(api_routes, "SUPABASE_URL", "https://supabase.example.test")
    monkeypatch.setattr(api_routes, "SUPABASE_SERVICE_ROLE_KEY", "k")
    uid = str(uuid4())
    row = {"id": str(uuid4()), "owner_id": uid, "tool": "t", "status": "pending"}
    db.tables.setdefault("mcp_approvals", []).append(row)
    token = jwt_service.create_access_token({"id": uid, "email": "o@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {token}"}) as client:
        assert client.post(f"/api/v1/approvals/{row['id']}", json={"decision": "allow"}).json() == {"status": "allowed"}
        assert client.post(f"/api/v1/approvals/{row['id']}", json={"decision": "allow"}).status_code == 422
        assert client.post(f"/api/v1/approvals/{row['id']}", json={"decision": "bogus"}).status_code == 422
