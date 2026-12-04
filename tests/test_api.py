import pytest
from fastapi.testclient import TestClient

import app.api.routes as api_routes
import app.main as api
import app.services.agent_service as agent_service
from tests.agent_fakes import install_fake_agent
from tests.fake_store import InMemoryChatStore


@pytest.fixture
def client(monkeypatch):
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: store)
    import app.core.jwt as jwt_service
    from uuid import uuid4

    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", "test-only-signing-secret-at-least-32-bytes-long")
    monkeypatch.setattr(api_routes, "JWT_SECRET_KEY", "test-only-signing-secret-at-least-32-bytes-long")
    monkeypatch.setattr(api_routes, "SUPABASE_URL", "https://supabase.example.test")
    monkeypatch.setattr(api_routes, "SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    token = jwt_service.create_access_token({"id": str(uuid4()), "email": "api-test@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {token}"}) as test_client:
        yield test_client


class FakeGraph:
    def __init__(self, result=None, error=None):
        self.result = result or {
            "route": "chat",
            "final_response": "Hello from the test agent.",
        }
        self.error = error
        self.last_input = None
        self.last_config = None

    def invoke(self, graph_input, config):
        self.last_input = graph_input
        self.last_config = config
        if self.error:
            raise self.error
        return self.result


def configure_keys(monkeypatch):
    monkeypatch.setattr(agent_service, "GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setattr(agent_service, "TAVILY_API_KEY", "test-tavily-key")


def test_liveness_does_not_require_provider_keys(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readiness_reports_missing_keys(monkeypatch, client):
    monkeypatch.setattr(agent_service, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(agent_service, "TAVILY_API_KEY", None)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert set(response.json()["missing_configuration"]) == {"GOOGLE_API_KEY", "TAVILY_API_KEY"}


def test_agent_endpoint_invokes_existing_graph(monkeypatch, client):
    configure_keys(monkeypatch)
    fake_graph = FakeGraph()
    install_fake_agent(monkeypatch, fake_graph)
    response = client.post("/api/v1/agent", json={"query": "  Hello  "})
    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "chat"
    assert body["final_response"] == "Hello from the test agent."
    assert body["query"] == "Hello"
    assert body["sources"] == []
    assert fake_graph.last_input == {"topic": "Hello"}


def test_research_response_includes_source_links(monkeypatch, client):
    configure_keys(monkeypatch)
    fake_graph = FakeGraph({
        "route": "research",
        "final_response": "Research report.",
        "research_attempts": 2,
        "review_approved": True,
        "review_summary": "The requirements were met.",
        "sources": [{
            "title": "LangGraph documentation",
            "url": "https://docs.example.org/langgraph",
            "snippet": "A graph whose nodes communicate using shared state.",
        }],
    })
    install_fake_agent(monkeypatch, fake_graph)
    response = client.post("/api/v1/agent", json={"query": "research LangGraph"})
    assert response.status_code == 200
    body = response.json()
    assert body["route"] == "research"
    assert body["research_attempts"] == 2
    assert body["review_approved"] is True
    assert body["sources"][0]["title"] == "LangGraph documentation"
    assert body["sources"][0]["url"] == "https://docs.example.org/langgraph"


def test_chat_alias_works(monkeypatch, client):
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph())
    response = client.post("/api/v1/chat", json={"query": "hello"})
    assert response.status_code == 200
    assert response.json()["final_response"] == "Hello from the test agent."


def test_agent_request_rejects_blank_query(client):
    response = client.post("/api/v1/agent", json={"query": "   "})
    assert response.status_code == 422


def test_agent_request_returns_service_unavailable_without_keys(monkeypatch, client):
    monkeypatch.setattr(agent_service, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(agent_service, "TAVILY_API_KEY", "test-tavily-key")
    response = client.post("/api/v1/agent", json={"query": "hello"})
    assert response.status_code == 503
    assert "GOOGLE_API_KEY" in response.json()["detail"]["missing_configuration"]


def test_blank_agent_output_is_not_returned_as_success(monkeypatch, client):
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph({"route": "chat", "final_response": "  "}))
    response = client.post("/api/v1/agent", json={"query": "hello"})
    assert response.status_code == 502
    assert "usable final response" in response.json()["detail"]["message"]


def test_provider_exception_returns_safe_error_and_request_id(monkeypatch, client):
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph(error=RuntimeError("provider secret/internal details")))
    response = client.post("/api/v1/agent", json={"query": "hello"})
    assert response.status_code == 502
    assert "request_id" in response.json()["detail"]
    assert "provider secret" not in response.text


def test_openapi_docs_are_available(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"] == api.APP_NAME
    assert "/api/v1/agent" in response.json()["paths"]


def test_root_lists_ui_docs_and_health_routes(client):
    response = client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["ui"] == "/ui"
    assert body["docs"] == "/docs"
    assert body["health"] == "/health"
    assert body["agent_endpoint"] == "POST /api/v1/agent"


def test_conversation_history_can_be_listed_loaded_and_deleted(monkeypatch, client):
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph())
    create = client.post("/api/v1/agent", json={"query": "Remember this chat title"})
    assert create.status_code == 200
    conversation_id = create.json()["conversation_id"]

    listing = client.get("/api/v1/conversations")
    assert listing.status_code == 200
    assert listing.json()[0]["conversation_id"] == conversation_id

    history = client.get(f"/api/v1/conversations/{conversation_id}")
    assert history.status_code == 200
    assert [message["role"] for message in history.json()["messages"]] == ["user", "assistant"]
    assert history.json()["title"] == "Remember this chat title"

    deleted = client.delete(f"/api/v1/conversations/{conversation_id}")
    assert deleted.status_code == 200
    assert client.get(f"/api/v1/conversations/{conversation_id}").status_code == 404


def test_stream_endpoint_returns_sse_headers_and_events(monkeypatch, client):
    import app.api.routes as routes

    configure_keys(monkeypatch)

    async def fake_stream(body, owner_id, conversation_id):
        yield f'event: meta\ndata: {{"conversation_id":"{conversation_id}"}}\n\n'
        yield 'event: token\ndata: {"text":"hello"}\n\n'
        yield 'event: done\ndata: {"final_response":"hello"}\n\n'

    monkeypatch.setattr(routes, "stream_agent_events", fake_stream)
    response = client.post("/api/v1/agent/stream", json={"query": "hello"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: token" in response.text
    assert '"text":"hello"' in response.text


def test_conversation_history_is_isolated_by_user_id(monkeypatch, client, tmp_path):
    configure_keys(monkeypatch)
    install_fake_agent(monkeypatch, FakeGraph())
    response = client.post("/api/v1/agent", json={"query": "Private session question"})
    conversation_id = response.json()["conversation_id"]

    import app.core.jwt as jwt_service
    from uuid import uuid4

    other_token = jwt_service.create_access_token({"id": str(uuid4()), "email": "other@example.com"})
    other_client = TestClient(api.app, headers={"Authorization": f"Bearer {other_token}"})
    other_history = other_client.get(f"/api/v1/conversations/{conversation_id}")
    assert other_history.status_code == 404
    other_client.close()
