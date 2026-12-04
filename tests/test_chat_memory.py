import asyncio
from uuid import uuid4

import app.services.agent_service as agent_service
from app.services.chat_memory import ConversationNotFoundError
from tests.fake_store import InMemoryChatStore


def test_store_persists_full_messages_and_scopes_by_owner():
    store = InMemoryChatStore()
    conversation = store.create_conversation("owner-a")
    conversation_id = conversation["conversation_id"]
    store.append_turn(
        conversation_id,
        "Hello",
        "Hi there",
        {"route": "chat", "sources": []},
    )

    detail = store.get_conversation("owner-a", conversation_id)
    messages, has_older = store.get_messages("owner-a", conversation_id)

    assert detail["title"] == "Hello"
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[1]["content"] == "Hi there"
    assert messages[1]["route"] == "chat"
    assert messages[1]["usage"] is None  # Legacy messages without a report stay unrecorded.
    assert detail["usage_summary"] is None
    assert has_older is False
    assert store.list_conversations("owner-a")[0]["message_count"] == 2
    assert store.list_conversations("owner-b") == []

    try:
        store.get_conversation("owner-b", conversation_id)
        assert False, "Conversation should be hidden from a different owner"
    except ConversationNotFoundError:
        pass


def test_history_can_be_deleted_with_cascade():
    store = InMemoryChatStore()
    conversation_id = store.create_conversation("owner-a")["conversation_id"]
    store.append_turn(conversation_id, "Question", "Answer")

    assert store.delete_conversation("owner-a", conversation_id) is True
    assert store.list_conversations("owner-a") == []


def test_context_keeps_last_five_turns_and_summarizes_older_turns(monkeypatch):
    store = InMemoryChatStore()
    conversation_id = store.create_conversation("owner-a")["conversation_id"]
    for index in range(1, 8):
        store.append_turn(conversation_id, f"Question {index}", f"Answer {index}")

    async def fake_summary(previous_summary, messages):
        return previous_summary + " Older turns summarized: " + ", ".join(
            message["content"] for message in messages if message["role"] == "user"
        )

    monkeypatch.setattr(agent_service, "_summarize_history", fake_summary)
    context = asyncio.run(agent_service.prepare_conversation_context(store, conversation_id))
    summary, summarized_through_id, unsummarized = store.get_context_snapshot(conversation_id)

    assert "Older turns summarized: Question 1, Question 2" in summary
    assert "Question 1" not in context.split("Recent conversation", 1)[1]
    assert "Question 3" in context
    assert "Question 7" in context
    assert summarized_through_id > 0
    assert len(unsummarized) == 10

def test_usage_report_is_attached_to_assistant_message_and_chat_total():
    store = InMemoryChatStore()
    conversation_id = store.create_conversation("owner-a")["conversation_id"]
    request_id = str(uuid4())
    store.append_turn(conversation_id, "Research this", "A sourced answer", {"request_id": request_id})
    report = {
        "recorded": True,
        "calls": [{
            "sequence": 1, "step": "planner", "model": "gemini/test",
            "input_tokens": 100, "output_tokens": 25, "reasoning_tokens": 5,
            "duration_ms": 900, "fallback": False, "status": "success",
        }],
        "total_calls": 1, "input_tokens": 100, "output_tokens": 25,
        "total_tokens": 125, "reasoning_tokens": 5,
        "tokens_complete": True, "reasoning_tokens_complete": True,
        "search_count": 2, "rewrite_attempts": 1, "fallback_used": False,
        "total_elapsed_ms": 2200,
    }
    store.save_usage_report("owner-a", conversation_id, request_id, report)

    messages, _ = store.get_messages("owner-a", conversation_id)
    summary = store.get_conversation("owner-a", conversation_id)["usage_summary"]
    assert messages[-1]["usage"] == report
    assert summary["prompt_count"] == 1
    assert summary["total_calls"] == 1
    assert summary["total_tokens"] == 125
    assert summary["search_count"] == 2
    assert summary["rewrite_attempts"] == 1
    assert summary["total_elapsed_ms"] == 2200
