from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.api.routes as api_routes
import app.main as api
import app.services.agent_service as agent_service
from tests.fake_store import InMemoryChatStore


@pytest.fixture
def client(monkeypatch):
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    monkeypatch.setattr(agent_service, "get_chat_store", lambda: store)
    import app.core.jwt as jwt_service

    monkeypatch.setattr(jwt_service, "JWT_SECRET_KEY", "test-only-signing-secret-at-least-32-bytes-long")
    monkeypatch.setattr(api_routes, "JWT_SECRET_KEY", "test-only-signing-secret-at-least-32-bytes-long")
    monkeypatch.setattr(api_routes, "SUPABASE_URL", "https://supabase.example.test")
    monkeypatch.setattr(api_routes, "SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    token = jwt_service.create_access_token({"id": str(uuid4()), "email": "canvas-test@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {token}"}) as test_client:
        yield test_client


def test_editing_user_message_truncates_later_turns_and_resets_context(monkeypatch, client):
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    owner_id = api_routes.decode_access_token(client.headers["Authorization"].split()[1])["sub"]
    conversation_id = store.create_conversation(owner_id)["conversation_id"]
    store.append_turn(conversation_id, "First question", "First answer", {"request_id": str(uuid4())})
    second_request_id = str(uuid4())
    store.append_turn(conversation_id, "Second question", "Second answer", {"request_id": second_request_id})
    store.save_usage_report(owner_id, conversation_id, second_request_id, {
        "total_calls": 1, "input_tokens": 25, "output_tokens": 10, "total_tokens": 35,
        "tokens_complete": True, "reasoning_tokens_complete": True, "total_elapsed_ms": 100,
    })
    original, _ = store.get_messages(owner_id, conversation_id)
    first_user_id = original[0]["id"]

    response = client.patch(
        f"/api/v1/conversations/{conversation_id}/messages/{first_user_id}",
        json={"content": "Updated first question"},
    )

    assert response.status_code == 200
    assert response.json()["updated"] is True
    messages, _ = store.get_messages(owner_id, conversation_id)
    assert [(item["role"], item["content"]) for item in messages] == [
        ("user", "Updated first question")
    ]
    conversation = store.get_conversation(owner_id, conversation_id)
    assert conversation["summary"] == ""
    # The later answer is removed from chat history, but its already-incurred token usage remains counted.
    assert conversation["usage_summary"]["prompt_count"] == 1
    assert conversation["usage_summary"]["total_tokens"] == 35
    assert store.list_conversations(owner_id)[0]["title"] == "Updated first question"


def test_canvas_update_persists_assistant_markdown_without_changing_turns(monkeypatch, client):
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    owner_id = api_routes.decode_access_token(client.headers["Authorization"].split()[1])["sub"]
    conversation_id = store.create_conversation(owner_id)["conversation_id"]
    store.append_turn(
        conversation_id,
        "Research a topic",
        "Original report",
        {"request_id": str(uuid4()), "export_title": "Research report"},
    )
    messages, _ = store.get_messages(owner_id, conversation_id)
    assistant_id = messages[1]["id"]
    updated_markdown = "# Updated report\n\nNew conclusion and recommendations."

    response = client.put(
        f"/api/v1/conversations/{conversation_id}/messages/{assistant_id}",
        json={"content": updated_markdown},
    )

    assert response.status_code == 200
    history = client.get(f"/api/v1/conversations/{conversation_id}?limit=500")
    assert history.status_code == 200
    payload = history.json()
    assert len(payload["messages"]) == 2
    assert payload["messages"][1]["content"] == updated_markdown
    assert payload["messages"][1]["export_markdown"] == updated_markdown
    assert payload["messages"][1]["export_title"] == "Research report"


def test_canvas_accepts_export_sized_reports(monkeypatch, client):
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    owner_id = api_routes.decode_access_token(client.headers["Authorization"].split()[1])["sub"]
    conversation_id = store.create_conversation(owner_id)["conversation_id"]
    store.append_turn(conversation_id, "Research a topic", "Original report")
    messages, _ = store.get_messages(owner_id, conversation_id)
    assistant_id = messages[1]["id"]
    long_report = "# Detailed research\n\n" + ("Evidence and analysis.\n\n" * 1_500)

    response = client.put(
        f"/api/v1/conversations/{conversation_id}/messages/{assistant_id}",
        json={"content": long_report},
    )

    assert response.status_code == 200
    saved, _ = store.get_messages(owner_id, conversation_id)
    assert saved[1]["content"] == long_report.strip()


def test_message_edit_endpoints_reject_wrong_message_roles(monkeypatch, client):
    store = InMemoryChatStore()
    monkeypatch.setattr(api_routes, "get_chat_store", lambda: store)
    owner_id = api_routes.decode_access_token(client.headers["Authorization"].split()[1])["sub"]
    conversation_id = store.create_conversation(owner_id)["conversation_id"]
    store.append_turn(conversation_id, "Question", "Answer")
    messages, _ = store.get_messages(owner_id, conversation_id)

    edit_assistant_as_user = client.patch(
        f"/api/v1/conversations/{conversation_id}/messages/{messages[1]['id']}",
        json={"content": "Wrong role"},
    )
    edit_user_as_assistant = client.put(
        f"/api/v1/conversations/{conversation_id}/messages/{messages[0]['id']}",
        json={"content": "Wrong role"},
    )

    assert edit_assistant_as_user.status_code == 404
    assert edit_user_as_assistant.status_code == 404
