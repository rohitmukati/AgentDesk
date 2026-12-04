"""User feedback (thumbs up/down) is attached to the LangSmith run of the answer, safely and only by its owner."""
from uuid import uuid4

import pytest

import app.api.routes as api_routes
import app.observability.feedback as feedback
import app.services.agent_service as agent_service
from tests.agent_fakes import install_fake_agent
from langsmith.utils import LangSmithAuthError, LangSmithConflictError
from tests.test_api import FakeGraph, client, configure_keys  # noqa: F401  (client is a pytest fixture)

GOOGLE_KEY = "AIza" + "A" * 35


class FakeLangSmith:
    def __init__(self, *, create_fails=None, update_fails=False):
        self.created, self.updated = [], []
        self.create_fails, self.update_fails = create_fails, update_fails

    def create_feedback(self, **kwargs):
        if self.create_fails:
            raise self.create_fails
        self.created.append(kwargs)

    def update_feedback(self, fid, **kwargs):
        if self.update_fails:
            raise RuntimeError("langsmith down")
        self.updated.append((fid, kwargs))


@pytest.fixture
def tracing_on(monkeypatch):
    monkeypatch.setattr(feedback, "tracing_enabled", lambda: True)


def test_nothing_is_sent_when_tracing_is_off(monkeypatch):
    monkeypatch.setattr(feedback, "tracing_enabled", lambda: False)
    monkeypatch.setattr(feedback, "_client", lambda: pytest.fail("must not create a client when tracing is off"))
    assert feedback.record_feedback(request_id=uuid4(), owner_id="u", vote="up") is False


def test_vote_is_written_to_the_run_with_a_stable_id(tracing_on, monkeypatch):
    fake = FakeLangSmith()
    monkeypatch.setattr(feedback, "_client", lambda: fake)
    request_id = uuid4()

    assert feedback.record_feedback(request_id=request_id, owner_id="owner-1", vote="down", comment="wrong year") is True

    sent = fake.created[0]
    assert sent["run_id"] == str(request_id)
    assert sent["key"] == "user_score" and sent["score"] == 0.0
    assert sent["feedback_id"] == feedback.feedback_id(request_id, "owner-1")
    assert feedback.feedback_id(request_id, "owner-1") != feedback.feedback_id(request_id, "owner-2")
    assert "owner-1" not in repr(sent), "the raw user id must not be sent"


def test_changing_a_vote_updates_instead_of_duplicating(tracing_on, monkeypatch):
    fake = FakeLangSmith(create_fails=LangSmithConflictError("Conflict for /feedback"))
    monkeypatch.setattr(feedback, "_client", lambda: fake)
    request_id = uuid4()

    assert feedback.record_feedback(request_id=request_id, owner_id="u", vote="up") is True

    assert fake.updated and fake.updated[0][0] == feedback.feedback_id(request_id, "u")
    assert fake.updated[0][1]["score"] == 1.0


def test_langsmith_outage_is_swallowed(tracing_on, monkeypatch):
    monkeypatch.setattr(feedback, "_client", lambda: FakeLangSmith(create_fails=LangSmithConflictError("x"), update_fails=True))
    assert feedback.record_feedback(request_id=uuid4(), owner_id="u", vote="up") is False


@pytest.mark.parametrize("error", [
    LangSmithAuthError("Authentication failed for /feedback"),
    ConnectionError("network down"),
    RuntimeError("500 server error"),
])
def test_only_a_conflict_is_treated_as_already_rated(tracing_on, monkeypatch, error):
    """A permission or network failure must be reported as not recorded, never retried as an 'update'."""
    fake = FakeLangSmith(create_fails=error)
    monkeypatch.setattr(feedback, "_client", lambda: fake)
    assert feedback.record_feedback(request_id=uuid4(), owner_id="u", vote="up") is False
    assert fake.updated == []


def test_permission_failures_get_an_actionable_hint():
    assert "tracing-only key" in feedback.permission_hint(LangSmithAuthError("Authentication failed"))
    assert "tracing-only key" in feedback.permission_hint(RuntimeError("403 Forbidden"))
    assert feedback.permission_hint(ConnectionError("network down")) == ""


def test_comments_are_scrubbed_and_bounded(tracing_on, monkeypatch):
    fake = FakeLangSmith()
    monkeypatch.setattr(feedback, "_client", lambda: fake)
    feedback.record_feedback(request_id=uuid4(), owner_id="u", vote="down", comment=f"my key {GOOGLE_KEY} " + "x" * 2000)
    comment = fake.created[0]["comment"]
    assert GOOGLE_KEY not in comment and len(comment) <= feedback.MAX_COMMENT_CHARS + 30


# ── HTTP endpoint ────────────────────────────────────────────────────────────

def _answer(client, monkeypatch):  # noqa: F811
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph())
    return client.post("/api/v1/agent", json={"query": "Hello"}).json()


def test_owner_can_rate_an_answer(client, monkeypatch):  # noqa: F811
    answer = _answer(client, monkeypatch)
    calls = []
    monkeypatch.setattr(api_routes, "record_feedback", lambda **kw: calls.append(kw) or True)

    response = client.post("/api/v1/feedback", json={
        "conversation_id": answer["conversation_id"], "request_id": answer["request_id"], "vote": "up",
    })

    assert response.status_code == 200 and response.json() == {"recorded": True}
    assert str(calls[0]["request_id"]) == answer["request_id"] and calls[0]["vote"] == "up"


def test_history_exposes_the_request_id_of_each_answer(client, monkeypatch):  # noqa: F811
    answer = _answer(client, monkeypatch)
    history = client.get(f"/api/v1/conversations/{answer['conversation_id']}").json()
    assistant = [m for m in history["messages"] if m["role"] == "assistant"][0]
    user = [m for m in history["messages"] if m["role"] == "user"][0]
    assert assistant["request_id"] == answer["request_id"]
    assert user["request_id"] is None


def test_cannot_rate_an_answer_that_is_not_in_the_conversation(client, monkeypatch):  # noqa: F811
    answer = _answer(client, monkeypatch)
    monkeypatch.setattr(api_routes, "record_feedback", lambda **kw: pytest.fail("must not write feedback"))

    response = client.post("/api/v1/feedback", json={
        "conversation_id": answer["conversation_id"], "request_id": str(uuid4()), "vote": "down",
    })
    assert response.status_code == 404


def test_cannot_rate_in_someone_elses_conversation(client, monkeypatch):  # noqa: F811
    answer = _answer(client, monkeypatch)
    monkeypatch.setattr(api_routes, "record_feedback", lambda **kw: pytest.fail("must not write feedback"))
    from fastapi.testclient import TestClient

    import app.core.jwt as jwt_service
    import app.main as api

    stranger = jwt_service.create_access_token({"id": str(uuid4()), "email": "stranger@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {stranger}"}) as other:
        response = other.post("/api/v1/feedback", json={
            "conversation_id": answer["conversation_id"], "request_id": answer["request_id"], "vote": "down",
        })
    assert response.status_code == 404


def test_feedback_requires_login_and_valid_votes(client):  # noqa: F811
    from fastapi.testclient import TestClient

    import app.main as api

    body = {"conversation_id": str(uuid4()), "request_id": str(uuid4()), "vote": "up"}
    with TestClient(api.app) as anonymous:
        assert anonymous.post("/api/v1/feedback", json=body).status_code == 401
    assert client.post("/api/v1/feedback", json={**body, "vote": "meh"}).status_code == 422


def test_feedback_source_type_is_one_the_langsmith_client_accepts(tracing_on, monkeypatch):
    """The real client rejects unknown source types ('app' was one) and the vote is silently lost, so check the enum."""
    from langsmith.schemas import FeedbackSourceType

    fake = FakeLangSmith()
    monkeypatch.setattr(feedback, "_client", lambda: fake)
    assert feedback.record_feedback(request_id=uuid4(), owner_id="u1", vote="down")
    FeedbackSourceType(fake.created[0]["feedback_source_type"])  # raises ValueError for an invalid value
