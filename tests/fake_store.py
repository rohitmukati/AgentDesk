
import threading
from typing import Any
from uuid import uuid4

from app.services.chat_memory import ConversationNotFoundError, utc_now


class InMemoryChatStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._conversations: dict[str, dict[str, Any]] = {}
        self._messages: list[dict[str, Any]] = []
        self._usage_reports: dict[str, dict[str, Any]] = {}
        self._usage_conversations: dict[str, str] = {}
        self._next_message_id = 1

    def save_usage_report(self, owner_id, conversation_id, request_id, report):
        with self._lock:
            self._usage_reports[str(request_id)] = dict(report)
            self._usage_conversations[str(request_id)] = str(conversation_id)

    def _usage_summary(self, conversation_id):
        reports = [
            report for request_id, report in self._usage_reports.items()
            if self._usage_conversations.get(request_id) == str(conversation_id)
        ]
        if not reports:
            return None
        reasoning_values = [item.get("reasoning_tokens") for item in reports if item.get("reasoning_tokens") is not None]
        return {
            "prompt_count": len(reports),
            "total_calls": sum(int(item.get("total_calls", 0) or 0) for item in reports),
            "input_tokens": sum(int(item.get("input_tokens", 0) or 0) for item in reports),
            "output_tokens": sum(int(item.get("output_tokens", 0) or 0) for item in reports),
            "total_tokens": sum(int(item.get("total_tokens", 0) or 0) for item in reports),
            "reasoning_tokens": sum(int(value or 0) for value in reasoning_values) if reasoning_values else None,
            "tokens_complete": all(bool(item.get("tokens_complete", False)) for item in reports),
            "reasoning_tokens_complete": all(bool(item.get("reasoning_tokens_complete", False)) for item in reports),
            "search_count": sum(int(item.get("search_count", 0) or 0) for item in reports),
            "rewrite_attempts": sum(int(item.get("rewrite_attempts", 0) or 0) for item in reports),
            "fallback_used": any(bool(item.get("fallback_used", False)) for item in reports),
            "total_elapsed_ms": sum(int(item.get("total_elapsed_ms", 0) or 0) for item in reports),
        }

    def _owned(self, owner_id: str, conversation_id: str) -> dict[str, Any]:
        row = self._conversations.get(str(conversation_id))
        if row is None or row["owner_id"] != owner_id:
            raise ConversationNotFoundError("Conversation not found.")
        return row

    def create_conversation(self, owner_id: str) -> dict[str, Any]:
        conversation_id = str(uuid4())
        now = utc_now()
        with self._lock:
            self._conversations[conversation_id] = {
                "id": conversation_id,
                "owner_id": owner_id,
                "title": "New conversation",
                "summary": "",
                "summarized_through_id": 0,
                "created_at": now,
                "updated_at": now,
            }
        return {
            "conversation_id": conversation_id,
            "title": "New conversation",
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
        }

    def ensure_conversation(self, owner_id: str, conversation_id: str | None) -> str:
        if not conversation_id:
            return self.create_conversation(owner_id)["conversation_id"]
        return self._owned(owner_id, conversation_id)["id"]

    def append_turn(self, conversation_id, query, answer, metadata=None) -> None:
        with self._lock:
            conversation = self._conversations[str(conversation_id)]
            is_first = not any(m["conversation_id"] == str(conversation_id) for m in self._messages)
            for role, content, meta in (("user", query, {}), ("assistant", answer, metadata or {})):
                self._messages.append({
                    "id": self._next_message_id,
                    "conversation_id": str(conversation_id),
                    "role": role,
                    "content": content,
                    "metadata_json": meta,
                    "created_at": utc_now(),
                })
                self._next_message_id += 1
            if is_first:
                conversation["title"] = " ".join(query.split())[:76] or "New conversation"
            conversation["updated_at"] = utc_now()

    def list_conversations(self, owner_id: str, limit: int = 30) -> list[dict[str, Any]]:
        rows = [c for c in self._conversations.values() if c["owner_id"] == owner_id]
        rows.sort(key=lambda c: c["updated_at"], reverse=True)
        return [
            {
                "conversation_id": c["id"],
                "title": c["title"],
                "created_at": c["created_at"],
                "updated_at": c["updated_at"],
                "message_count": sum(1 for m in self._messages if m["conversation_id"] == c["id"]),
                "usage_summary": self._usage_summary(c["id"]),
            }
            for c in rows[: max(1, min(limit, 100))]
        ]

    def get_conversation(self, owner_id: str, conversation_id: str) -> dict[str, Any]:
        c = self._owned(owner_id, conversation_id)
        return {
            "conversation_id": c["id"],
            "title": c["title"],
            "summary": c["summary"],
            "created_at": c["created_at"],
            "updated_at": c["updated_at"],
            "usage_summary": self._usage_summary(c["id"]),
        }

    def get_messages(self, owner_id, conversation_id, limit: int = 500):
        self._owned(owner_id, conversation_id)
        bounded = max(1, min(limit, 500))
        rows = [m for m in self._messages if m["conversation_id"] == str(conversation_id)]
        has_older = len(rows) > bounded
        messages = []
        for m in rows[-bounded:]:
            meta = m["metadata_json"] if isinstance(m["metadata_json"], dict) else {}
            attached = meta.get("attachments") if m["role"] == "assistant" else None
            if isinstance(attached, list) and attached and messages and messages[-1]["role"] == "user":
                messages[-1]["attachments"] = attached
            messages.append({
                "id": m["id"],
                "role": m["role"],
                "content": m["content"],
                "sources": meta.get("sources", []),
                "tool_calls": meta.get("tool_calls", []) if m["role"] == "assistant" else [],
                "route": meta.get("route"),
                "request_id": meta.get("request_id") if m["role"] == "assistant" else None,
                "export_markdown": meta.get("export_markdown"),
                "export_title": meta.get("export_title"),
                "created_at": m["created_at"],
                "usage": self._usage_reports.get(str(meta.get("request_id"))) if m["role"] == "assistant" else None,
                "attachments": [],
            })
        return messages, has_older

    def edit_user_message(self, owner_id: str, conversation_id: str, message_id: int, content: str) -> bool:
        with self._lock:
            conversation = self._conversations.get(str(conversation_id))
            if not conversation or conversation["owner_id"] != owner_id:
                raise ConversationNotFoundError("Conversation not found.")
            target = next((m for m in self._messages if m["conversation_id"] == str(conversation_id) and m["id"] == int(message_id)), None)
            if not target or target["role"] != "user":
                return False
            target["content"] = content
            self._messages = [m for m in self._messages if not (m["conversation_id"] == str(conversation_id) and m["id"] > int(message_id))]
            first_user = next((m for m in self._messages if m["conversation_id"] == str(conversation_id) and m["role"] == "user"), None)
            if first_user and first_user["id"] == target["id"]:
                conversation["title"] = " ".join(content.split())[:76] or "New conversation"
            conversation["summary"] = ""
            conversation["summarized_through_id"] = 0
            conversation["updated_at"] = utc_now()
            return True

    def update_assistant_message(self, owner_id: str, conversation_id: str, message_id: int, content: str) -> bool:
        with self._lock:
            conversation = self._conversations.get(str(conversation_id))
            if not conversation or conversation["owner_id"] != owner_id:
                raise ConversationNotFoundError("Conversation not found.")
            target = next((m for m in self._messages if m["conversation_id"] == str(conversation_id) and m["id"] == int(message_id)), None)
            if not target or target["role"] != "assistant":
                return False
            target["content"] = content
            metadata = dict(target.get("metadata_json") or {})
            metadata["export_markdown"] = content
            target["metadata_json"] = metadata
            conversation["summary"] = ""
            conversation["summarized_through_id"] = 0
            conversation["updated_at"] = utc_now()
            return True

    def get_context_snapshot(self, conversation_id: str):
        c = self._conversations.get(str(conversation_id))
        if c is None:
            raise ConversationNotFoundError("Conversation not found.")
        rows = [
            {"id": m["id"], "role": m["role"], "content": m["content"]}
            for m in self._messages
            if m["conversation_id"] == str(conversation_id) and m["id"] > c["summarized_through_id"]
        ]
        return c["summary"] or "", int(c["summarized_through_id"]), rows

    def update_summary(self, conversation_id: str, summary: str, summarized_through_id: int) -> None:
        c = self._conversations[str(conversation_id)]
        c["summary"] = summary[:12000]
        c["summarized_through_id"] = summarized_through_id
        c["updated_at"] = utc_now()

    def delete_conversation(self, owner_id: str, conversation_id: str) -> bool:
        c = self._conversations.get(str(conversation_id))
        if c is None or c["owner_id"] != owner_id:
            return False
        del self._conversations[str(conversation_id)]
        self._messages = [m for m in self._messages if m["conversation_id"] != str(conversation_id)]
        request_ids = [key for key, value in self._usage_conversations.items() if value == str(conversation_id)]
        for request_id in request_ids:
            self._usage_conversations.pop(request_id, None)
            self._usage_reports.pop(request_id, None)
        return True