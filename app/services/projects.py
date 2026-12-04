"""Projects: a named group of chats that share instructions and files."""
from __future__ import annotations

import base64
import os
import re
from typing import Any
from uuid import UUID, uuid4

from app.core.attachments import PreparedAttachment, safe_name
from app.services.chat_memory import ConversationNotFoundError, _get_client, _is_uuid, utc_now
from app.services.workspace import FileInfo, Workspace, WorkspaceError

NAME_MAX = 80
INSTRUCTIONS_MAX = 8000


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


MAX_PROJECTS = _env_int("PROJECT_MAX_PER_USER", 50, 1, 1000)
MAX_PROJECT_FILES = _env_int("PROJECT_MAX_FILES", 20, 1, 200)
MAX_PROJECT_BYTES = _env_int("PROJECT_MAX_BYTES", 20_000_000, 100_000, 200_000_000)
FILE_PREFIX = "project-"


class ProjectNotFoundError(Exception):
    pass


class ProjectError(ValueError):
    """The request cannot be done. The message is safe to show to the user."""


def clean_name(name: Any) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise ProjectError("A project needs a name.")
    if len(text) > NAME_MAX:
        raise ProjectError(f"A project name may have at most {NAME_MAX} characters.")
    return text


def clean_instructions(text: Any) -> str:
    value = str(text or "").replace("\r\n", "\n").strip()
    if "\x00" in value:
        raise ProjectError("The instructions contain an invalid character.")
    if len(value) > INSTRUCTIONS_MAX:
        raise ProjectError(f"Instructions may have at most {INSTRUCTIONS_MAX} characters.")
    return value


# ── files ───────────────────────────────────────────────────────────────────────────────────────────────────────
def project_workspace(owner_id: str, project_id: str) -> Workspace:
    """The folder of one project's files. The caller must already have proved that the project belongs to the owner."""
    if not _is_uuid(project_id):
        raise ProjectNotFoundError("Project not found.")
    return Workspace(owner_id, f"{FILE_PREFIX}{UUID(str(project_id))}")


def _free_name(ws: Workspace, name: str) -> str:
    clean = re.sub(r"^\.+", "", safe_name(name)) or "file"
    stem, dot, ext = clean.rpartition(".") if "." in clean else (clean, "", "")
    for number in range(1, 100):
        candidate = clean if number == 1 else f"{stem} ({number}){dot}{ext}"
        if not ws.exists(candidate):
            return candidate
    raise ProjectError("Too many files with the same name.")


def add_project_file(ws: Workspace, item: PreparedAttachment) -> FileInfo:
    """Keep one validated attachment in the project. A name that exists gets ' (2)' so nothing is overwritten."""
    files = ws.list()
    if len(files) >= MAX_PROJECT_FILES:
        raise ProjectError(f"A project may hold at most {MAX_PROJECT_FILES} files. Delete one first.")
    data = item.text.encode("utf-8") if item.kind == "text" else base64.b64decode(item.data)
    if sum(f.size for f in files) + len(data) > MAX_PROJECT_BYTES:
        raise ProjectError(f"The project files may be at most {MAX_PROJECT_BYTES // 1_000_000} MB in total.")
    try:
        return ws.write_bytes(_free_name(ws, item.name), data)
    except WorkspaceError as exc:
        raise ProjectError(str(exc)) from exc


# ── store ───────────────────────────────────────────────────────────────────────────────────────────────────────
class ProjectStore:
    def __init__(self, client: Any | None = None):
        self.client = client or _get_client()

    def _row(self, owner_id: str, project_id: str) -> dict[str, Any]:
        if not _is_uuid(project_id):
            raise ProjectNotFoundError("Project not found.")
        result = (self.client.table("projects").select("id, name, instructions, created_at, updated_at")
                  .eq("id", str(project_id)).eq("owner_id", owner_id).execute())
        if not result.data:
            raise ProjectNotFoundError("Project not found.")
        return result.data[0]

    @staticmethod
    def _out(row: dict[str, Any]) -> dict[str, Any]:
        return {"project_id": str(row["id"]), "name": row["name"], "instructions": row.get("instructions") or "",
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def create_project(self, owner_id: str, name: str, instructions: str = "") -> dict[str, Any]:
        name, instructions = clean_name(name), clean_instructions(instructions)
        count = self.client.table("projects").select("id", count="exact").eq("owner_id", owner_id).execute()
        if (count.count or 0) >= MAX_PROJECTS:
            raise ProjectError(f"You can have at most {MAX_PROJECTS} projects. Delete one first.")
        now = utc_now()
        row = {"id": str(uuid4()), "owner_id": owner_id, "name": name, "instructions": instructions,
               "created_at": now, "updated_at": now}
        self.client.table("projects").insert(row).execute()
        return self._out(row)

    def list_projects(self, owner_id: str) -> list[dict[str, Any]]:
        result = (self.client.table("projects").select("id, name, instructions, created_at, updated_at")
                  .eq("owner_id", owner_id).order("updated_at", desc=True).limit(MAX_PROJECTS).execute())
        return [self._out(row) for row in result.data or []]

    def get_project(self, owner_id: str, project_id: str) -> dict[str, Any]:
        return self._out(self._row(owner_id, project_id))

    def update_project(self, owner_id: str, project_id: str, name: str | None = None,
                       instructions: str | None = None) -> dict[str, Any]:
        row = self._row(owner_id, project_id)
        changes: dict[str, Any] = {}
        if name is not None:
            changes["name"] = clean_name(name)
        if instructions is not None:
            changes["instructions"] = clean_instructions(instructions)
        if changes:
            changes["updated_at"] = utc_now()
            self.client.table("projects").update(changes).eq("id", row["id"]).eq("owner_id", owner_id).execute()
            row = {**row, **changes}
        return self._out(row)

    def delete_project(self, owner_id: str, project_id: str) -> bool:
        if not _is_uuid(project_id):
            return False
        result = self.client.table("projects").delete().eq("id", str(project_id)).eq("owner_id", owner_id).execute()
        return len(result.data or []) > 0    # the chats keep living: the column is `on delete set null`

    # -- chats in a project ---------------------------------------------------------------------------------------
    def set_conversation_project(self, owner_id: str, conversation_id: str, project_id: str | None) -> None:
        if not _is_uuid(conversation_id):
            raise ConversationNotFoundError("Conversation not found.")
        if project_id is not None:
            self._row(owner_id, project_id)       # raises ProjectNotFoundError unless it is this owner's project
        result = (self.client.table("conversations").update({"project_id": str(project_id) if project_id else None})
                  .eq("id", str(conversation_id)).eq("owner_id", owner_id).execute())
        if not result.data:
            raise ConversationNotFoundError("Conversation not found.")

    def get_conversation_project_id(self, owner_id: str, conversation_id: str) -> str | None:
        if not _is_uuid(conversation_id):
            raise ConversationNotFoundError("Conversation not found.")
        result = (self.client.table("conversations").select("project_id")
                  .eq("id", str(conversation_id)).eq("owner_id", owner_id).execute())
        if not result.data:
            raise ConversationNotFoundError("Conversation not found.")
        value = result.data[0].get("project_id")
        return str(value) if value else None

    def chat_project_map(self, owner_id: str, limit: int = 200) -> dict[str, str]:
        """conversation id -> project id for this owner's chats that belong to a project (chats without a project are left out)."""
        result = (self.client.table("conversations").select("id, project_id").eq("owner_id", owner_id)
                  .order("updated_at", desc=True).limit(max(1, min(limit, 500))).execute())
        return {str(row["id"]): str(row["project_id"]) for row in result.data or [] if row.get("project_id")}

    def list_project_conversations(self, owner_id: str, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        self._row(owner_id, project_id)
        result = (self.client.table("conversations").select("id, title, created_at, updated_at, messages(count)")
                  .eq("owner_id", owner_id).eq("project_id", str(project_id))
                  .order("updated_at", desc=True).limit(max(1, min(limit, 100))).execute())
        records = []
        for row in result.data or []:
            counts = row.get("messages") or [{"count": 0}]
            records.append({"conversation_id": row["id"], "title": row["title"], "created_at": row["created_at"],
                            "updated_at": row["updated_at"], "message_count": counts[0]["count"]})
        return records


def get_project_store() -> ProjectStore:
    return ProjectStore()
