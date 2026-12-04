import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any
from uuid import UUID, uuid4

from supabase import Client, create_client

from app.core.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL
from app.llm.pricing import annotate_cost


logger = logging.getLogger("research_agent.chat_memory")


class ConversationNotFoundError(Exception):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_uuid(value: Any) -> bool:
    try:
        UUID(str(value))
        return True
    except ValueError:
        return False


@lru_cache(maxsize=1)
def _get_client() -> Client:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY .env mein set karo.")
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


class ChatMemoryStore:
    def __init__(self, client: Client | None = None):
        self.client = client or _get_client()

    def save_usage_report(self, owner_id: str, conversation_id: str, request_id: str, report: dict[str, Any]) -> None:
        """Persist one prompt's detailed usage. Caller should treat failures as non-fatal."""
        safe_report = _json_safe(report)
        self.client.table("prompt_usage").upsert({
            "request_id": str(request_id),
            "owner_id": str(owner_id),
            "conversation_id": str(conversation_id),
            "total_calls": int(safe_report.get("total_calls", 0) or 0),
            "input_tokens": int(safe_report.get("input_tokens", 0) or 0),
            "output_tokens": int(safe_report.get("output_tokens", 0) or 0),
            "reasoning_tokens": int(safe_report.get("reasoning_tokens", 0) or 0),
            "tokens_complete": bool(safe_report.get("tokens_complete", False)),
            "reasoning_tokens_complete": bool(safe_report.get("reasoning_tokens_complete", False)),
            "search_count": int(safe_report.get("search_count", 0) or 0),
            "rewrite_attempts": int(safe_report.get("rewrite_attempts", 0) or 0),
            "fallback_used": bool(safe_report.get("fallback_used", False)),
            "elapsed_ms": int(safe_report.get("total_elapsed_ms", 0) or 0),
            "report_json": safe_report,
            "created_at": utc_now(),
        }, on_conflict="request_id").execute()

    def _usage_reports(self, owner_id: str, conversation_id: str) -> dict[str, dict[str, Any]]:
        try:
            result = (
                self.client.table("prompt_usage")
                .select("request_id, report_json")
                .eq("owner_id", owner_id)
                .eq("conversation_id", conversation_id)
                .execute()
            )
        except Exception as exc:
            # Existing deployments remain usable before the one-time usage-table migration.
            logger.debug("Usage history unavailable (table migration may not have run): %s", type(exc).__name__)
            return {}
        reports: dict[str, dict[str, Any]] = {}
        for row in result.data or []:
            report = row.get("report_json")
            if isinstance(report, dict):
                reports[str(row.get("request_id"))] = annotate_cost(report)  # older reports get priced on read
        return reports

    def _usage_summaries(self, owner_id: str, conversation_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not conversation_ids:
            return {}
        try:
            result = (
                self.client.table("prompt_usage")
                .select("conversation_id, report_json")
                .eq("owner_id", owner_id)
                .in_("conversation_id", conversation_ids)
                .execute()
            )
        except Exception as exc:
            logger.debug("Chat usage totals unavailable (table migration may not have run): %s", type(exc).__name__)
            return {}
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in result.data or []:
            report = row.get("report_json")
            if isinstance(report, dict):
                grouped.setdefault(str(row.get("conversation_id")), []).append(annotate_cost(report))
        summaries: dict[str, dict[str, Any]] = {}

        def total_metric_complete(item: dict[str, Any]) -> bool:
            explicit = item.get("total_tokens_complete")
            if explicit is not None:
                return bool(explicit)
            item_calls = [call for call in (item.get("calls") or []) if isinstance(call, dict)]
            if item_calls:
                return all(
                    call.get("total_tokens") is not None
                    or (call.get("input_tokens") is not None and call.get("output_tokens") is not None)
                    for call in item_calls
                )
            if int(item.get("total_calls", 0) or 0) == 0:
                return True
            return bool(item.get("tokens_complete", False))

        def metric_complete(item: dict[str, Any], metric: str) -> bool:
            explicit = item.get(f"{metric}_tokens_complete")
            if explicit is not None:
                return bool(explicit)
            item_calls = [call for call in (item.get("calls") or []) if isinstance(call, dict)]
            if item_calls:
                token_key = f"{metric}_tokens"
                return all(call.get(token_key) is not None for call in item_calls)
            if int(item.get("total_calls", 0) or 0) == 0:
                return True
            return bool(item.get("tokens_complete", False))

        for conversation_id, reports in grouped.items():
            token_complete = all(bool(item.get("tokens_complete", False)) for item in reports)
            total_complete = all(total_metric_complete(item) for item in reports)
            input_complete = all(metric_complete(item, "input") for item in reports)
            output_complete = all(metric_complete(item, "output") for item in reports)
            reasoning_complete = all(bool(item.get("reasoning_tokens_complete", False)) for item in reports)
            reasoning_values = [item.get("reasoning_tokens") for item in reports if item.get("reasoning_tokens") is not None]
            llm_elapsed_ms = 0
            input_reported_calls = 0
            output_reported_calls = 0
            reasoning_reported_calls = 0
            reasoning_derived_total = 0
            total_reported_calls = 0
            total_known_calls = 0
            for item in reports:
                item_calls = [call for call in (item.get("calls") or []) if isinstance(call, dict)]
                input_count = item.get("input_tokens_reported_calls")
                output_count = item.get("output_tokens_reported_calls")
                reasoning_count = item.get("reasoning_tokens_reported_calls")
                total_count = item.get("total_tokens_reported_calls")
                input_reported_calls += int(input_count) if input_count is not None else sum(
                    call.get("input_tokens") is not None for call in item_calls
                )
                output_reported_calls += int(output_count) if output_count is not None else sum(
                    call.get("output_tokens") is not None for call in item_calls
                )
                reasoning_reported_calls += int(reasoning_count) if reasoning_count is not None else sum(
                    call.get("reasoning_tokens") is not None
                    and call.get("reasoning_tokens_source") != "derived_from_total"
                    for call in item_calls
                )
                reasoning_derived_calls = (
                    int(item.get("reasoning_tokens_derived_calls", 0) or 0)
                    if item.get("reasoning_tokens_derived_calls") is not None
                    else sum(call.get("reasoning_tokens_source") == "derived_from_total" for call in item_calls)
                )
                reasoning_derived_total += reasoning_derived_calls
                total_reported_calls += int(total_count) if total_count is not None else sum(
                    call.get("total_tokens") is not None for call in item_calls
                )
                known_count = item.get("total_tokens_known_calls")
                if known_count is not None:
                    total_known_calls += int(known_count)
                elif item_calls:
                    total_known_calls += sum(
                        call.get("total_tokens") is not None
                        or (call.get("input_tokens") is not None and call.get("output_tokens") is not None)
                        for call in item_calls
                    )
                elif int(item.get("total_calls", 0) or 0) == 0:
                    total_known_calls += 0
                elif total_metric_complete(item):
                    total_known_calls += int(item.get("total_calls", 0) or 0)
                if item.get("llm_elapsed_ms") is not None:
                    llm_elapsed_ms += int(item.get("llm_elapsed_ms", 0) or 0)
                else:
                    # Backward-compatible aggregation for reports saved before the
                    # cumulative provider-call duration was stored explicitly.
                    llm_elapsed_ms += sum(
                        max(0, int(call.get("duration_ms", 0) or 0))
                        for call in (item.get("calls") or [])
                        if isinstance(call, dict)
                    )
            summaries[conversation_id] = {
                "prompt_count": len(reports),
                "total_calls": sum(int(item.get("total_calls", 0) or 0) for item in reports),
                "input_tokens": sum(int(item.get("input_tokens", 0) or 0) for item in reports),
                "output_tokens": sum(int(item.get("output_tokens", 0) or 0) for item in reports),
                "total_tokens": sum(int(item.get("total_tokens", 0) or 0) for item in reports),
                "reasoning_tokens": sum(int(value or 0) for value in reasoning_values) if reasoning_values else None,
                "total_tokens_complete": total_complete,
                "total_tokens_reported_calls": total_reported_calls,
                "total_tokens_known_calls": total_known_calls,
                "input_tokens_complete": input_complete,
                "output_tokens_complete": output_complete,
                "input_tokens_reported_calls": input_reported_calls,
                "output_tokens_reported_calls": output_reported_calls,
                "reasoning_tokens_reported_calls": reasoning_reported_calls,
                "reasoning_tokens_derived_calls": reasoning_derived_total,
                "tokens_complete": token_complete,
                "reasoning_tokens_complete": reasoning_complete,
                "search_count": sum(int(item.get("search_count", 0) or 0) for item in reports),
                "rewrite_attempts": sum(int(item.get("rewrite_attempts", 0) or 0) for item in reports),
                "fallback_used": any(bool(item.get("fallback_used", False)) for item in reports),
                "total_elapsed_ms": sum(int(item.get("total_elapsed_ms", 0) or 0) for item in reports),
                "llm_elapsed_ms": llm_elapsed_ms,
                "cost_usd": round(sum(float(item.get("cost_usd") or 0) for item in reports), 8),
                "cost_complete": all(bool(item.get("cost_complete", False)) for item in reports),
                "cost_unpriced_models": sorted({m for item in reports for m in (item.get("cost_unpriced_models") or [])}),
            }
        return summaries

    def create_conversation(self, owner_id: str) -> dict[str, Any]:
        conversation_id = str(uuid4())
        now = utc_now()
        self.client.table("conversations").insert({
            "id": conversation_id,
            "owner_id": owner_id,
            "title": "New conversation",
            "created_at": now,
            "updated_at": now,
        }).execute()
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
        if not _is_uuid(conversation_id):
            raise ConversationNotFoundError("Conversation not found.")
        result = (
            self.client.table("conversations")
            .select("id")
            .eq("id", str(conversation_id))
            .eq("owner_id", owner_id)
            .execute()
        )
        if not result.data:
            raise ConversationNotFoundError("Conversation not found.")
        return result.data[0]["id"]

    def append_turn(
        self,
        conversation_id: str,
        query: str,
        answer: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        user_title = " ".join(query.split())[:76] or "New conversation"
        # metadata ko JSON-safe banao (purane json.dumps(default=str) jaisa)
        safe_metadata = _json_safe(metadata or {})
        self.client.rpc("append_turn", {
            "p_conversation_id": conversation_id,
            "p_query": query,
            "p_answer": answer,
            "p_metadata": safe_metadata,
            "p_title": user_title,
        }).execute()

    def list_conversations(self, owner_id: str, limit: int = 30) -> list[dict[str, Any]]:
        result = (
            self.client.table("conversations")
            .select("id, title, created_at, updated_at, messages(count)")
            .eq("owner_id", owner_id)
            .order("updated_at", desc=True)
            .limit(max(1, min(limit, 100)))
            .execute()
        )
        rows = result.data or []
        usage_summaries = self._usage_summaries(owner_id, [str(row["id"]) for row in rows])
        records = []
        for row in rows:
            counts = row.get("messages") or [{"count": 0}]
            records.append({
                "conversation_id": row["id"],
                "title": row["title"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "message_count": counts[0]["count"],
                "usage_summary": usage_summaries.get(str(row["id"])),
            })
        return records

    def get_conversation(self, owner_id: str, conversation_id: str) -> dict[str, Any]:
        if not _is_uuid(conversation_id):
            raise ConversationNotFoundError("Conversation not found.")
        result = (
            self.client.table("conversations")
            .select("id, title, summary, created_at, updated_at")
            .eq("id", conversation_id)
            .eq("owner_id", owner_id)
            .execute()
        )
        if not result.data:
            raise ConversationNotFoundError("Conversation not found.")
        row = result.data[0]
        return {
            "conversation_id": row["id"],
            "title": row["title"],
            "summary": row["summary"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "usage_summary": self._usage_summaries(owner_id, [str(row["id"])]).get(str(row["id"])),
        }

    def get_messages(
        self,
        owner_id: str,
        conversation_id: str,
        limit: int = 500,
    ) -> tuple[list[dict[str, Any]], bool]:
        self.get_conversation(owner_id, conversation_id)
        bounded_limit = max(1, min(limit, 500))
        result = (
            self.client.table("messages")
            .select("id, role, content, metadata_json, created_at")
            .eq("conversation_id", conversation_id)
            .order("id", desc=True)
            .limit(bounded_limit + 1)
            .execute()
        )
        rows = result.data
        has_older_messages = len(rows) > bounded_limit
        rows = list(reversed(rows[:bounded_limit]))
        usage_reports = self._usage_reports(owner_id, conversation_id)
        messages = []
        for row in rows:
            metadata = row.get("metadata_json")
            if not isinstance(metadata, dict):
                metadata = {}
            # append_turn stores the turn's metadata on the assistant row, but the files were attached to the user's
            # message, so show them there (the user row directly before this assistant row).
            attached = metadata.get("attachments") if row.get("role") == "assistant" else None
            if isinstance(attached, list) and attached and messages and messages[-1]["role"] == "user":
                messages[-1]["attachments"] = attached
            messages.append({
                "id": row["id"],
                "role": row["role"],
                "content": row["content"],
                "sources": metadata.get("sources", []),
                "tool_calls": metadata.get("tool_calls", []) if row.get("role") == "assistant" else [],
                "route": metadata.get("route"),
                "request_id": metadata.get("request_id") if row.get("role") == "assistant" else None,
                "export_markdown": metadata.get("export_markdown"),
                "export_title": metadata.get("export_title"),
                "created_at": row["created_at"],
                "usage": usage_reports.get(str(metadata.get("request_id"))) if row.get("role") == "assistant" else None,
                "attachments": [],
            })
        return messages, has_older_messages

    def edit_user_message(self, owner_id: str, conversation_id: str, message_id: int, content: str) -> bool:
        """Edit a user prompt and discard all later turns so the next run is a clean branch."""
        self.get_conversation(owner_id, conversation_id)
        found = (
            self.client.table("messages")
            .select("id, role")
            .eq("conversation_id", conversation_id)
            .eq("id", message_id)
            .execute()
        )
        if not found.data or found.data[0].get("role") != "user":
            return False

        self.client.table("messages").update({"content": content}).eq(
            "conversation_id", conversation_id
        ).eq("id", message_id).execute()
        self.client.table("messages").delete().eq("conversation_id", conversation_id).gt(
            "id", message_id
        ).execute()

        # The conversation summary may include messages we just removed. Reset it so the next
        # request rebuilds context from the edited branch instead of stale summarized text.
        update = {
            "summary": "",
            "summarized_through_id": 0,
            "updated_at": utc_now(),
        }
        first_user = (
            self.client.table("messages")
            .select("id")
            .eq("conversation_id", conversation_id)
            .eq("role", "user")
            .order("id")
            .limit(1)
            .execute()
        )
        if first_user.data and int(first_user.data[0]["id"]) == int(message_id):
            update["title"] = " ".join(content.split())[:76] or "New conversation"
        self.client.table("conversations").update(update).eq("id", conversation_id).eq(
            "owner_id", owner_id
        ).execute()

        return True

    def update_assistant_message(self, owner_id: str, conversation_id: str, message_id: int, content: str) -> bool:
        """Persist an edited canvas report on its existing assistant message."""
        self.get_conversation(owner_id, conversation_id)
        found = (
            self.client.table("messages")
            .select("id, role, metadata_json")
            .eq("conversation_id", conversation_id)
            .eq("id", message_id)
            .execute()
        )
        if not found.data or found.data[0].get("role") != "assistant":
            return False
        metadata = found.data[0].get("metadata_json")
        metadata = dict(metadata) if isinstance(metadata, dict) else {}
        metadata["export_markdown"] = content
        self.client.table("messages").update({
            "content": content,
            "metadata_json": _json_safe(metadata),
        }).eq("conversation_id", conversation_id).eq("id", message_id).execute()
        self.client.table("conversations").update({
            "summary": "",
            "summarized_through_id": 0,
            "updated_at": utc_now(),
        }).eq("id", conversation_id).eq("owner_id", owner_id).execute()
        return True

    def get_context_snapshot(self, conversation_id: str) -> tuple[str, int, list[dict[str, Any]]]:
        if not _is_uuid(conversation_id):
            raise ConversationNotFoundError("Conversation not found.")
        conversation = (
            self.client.table("conversations")
            .select("summary, summarized_through_id")
            .eq("id", conversation_id)
            .execute()
        )
        if not conversation.data:
            raise ConversationNotFoundError("Conversation not found.")
        row = conversation.data[0]
        through_id = int(row["summarized_through_id"] or 0)
        messages = (
            self.client.table("messages")
            .select("id, role, content")
            .eq("conversation_id", conversation_id)
            .gt("id", through_id)
            .order("id")
            .execute()
        )
        return row["summary"] or "", through_id, messages.data

    def update_summary(self, conversation_id: str, summary: str, summarized_through_id: int) -> None:
        self.client.table("conversations").update({
            "summary": summary[:12000],
            "summarized_through_id": summarized_through_id,
            "updated_at": utc_now(),
        }).eq("id", conversation_id).execute()

    def delete_conversation(self, owner_id: str, conversation_id: str) -> bool:
        if not _is_uuid(conversation_id):
            return False
        result = (
            self.client.table("conversations")
            .delete()
            .eq("id", conversation_id)
            .eq("owner_id", owner_id)
            .execute()
        )
        return len(result.data) > 0


def _json_safe(value: Any) -> Any:
    import json

    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def get_chat_store() -> ChatMemoryStore:
    return ChatMemoryStore()