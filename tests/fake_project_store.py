"""In-memory twin of ProjectStore for tests. It checks ownership against the fake chat store, like the real one does in SQL."""
import threading
from typing import Any
from uuid import UUID, uuid4

from app.services.chat_memory import ConversationNotFoundError, utc_now
from app.services.projects import MAX_PROJECTS, ProjectNotFoundError, ProjectError, clean_instructions, clean_name


def _uuid(value) -> bool:
    try:
        UUID(str(value))
        return True
    except ValueError:
        return False


class InMemoryProjectStore:
    def __init__(self, chat_store):
        self.chats = chat_store
        self._lock = threading.Lock()
        self._projects: dict[str, dict[str, Any]] = {}
        self._chat_project: dict[str, str] = {}

    def _row(self, owner_id, project_id):
        row = self._projects.get(str(project_id)) if _uuid(project_id) else None
        if row is None or row["owner_id"] != owner_id:
            raise ProjectNotFoundError("Project not found.")
        return row

    @staticmethod
    def _out(row):
        return {"project_id": row["id"], "name": row["name"], "instructions": row["instructions"],
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def create_project(self, owner_id, name, instructions=""):
        name, instructions = clean_name(name), clean_instructions(instructions)
        with self._lock:
            if sum(1 for p in self._projects.values() if p["owner_id"] == owner_id) >= MAX_PROJECTS:
                raise ProjectError(f"You can have at most {MAX_PROJECTS} projects. Delete one first.")
            now = utc_now()
            row = {"id": str(uuid4()), "owner_id": owner_id, "name": name, "instructions": instructions,
                   "created_at": now, "updated_at": now}
            self._projects[row["id"]] = row
        return self._out(row)

    def list_projects(self, owner_id):
        rows = [p for p in self._projects.values() if p["owner_id"] == owner_id]
        return [self._out(p) for p in sorted(rows, key=lambda p: p["updated_at"], reverse=True)]

    def get_project(self, owner_id, project_id):
        return self._out(self._row(owner_id, project_id))

    def update_project(self, owner_id, project_id, name=None, instructions=None):
        row = self._row(owner_id, project_id)
        with self._lock:
            if name is not None:
                row["name"] = clean_name(name)
            if instructions is not None:
                row["instructions"] = clean_instructions(instructions)
            row["updated_at"] = utc_now()
        return self._out(row)

    def delete_project(self, owner_id, project_id):
        if not _uuid(project_id):
            return False
        with self._lock:
            row = self._projects.get(str(project_id))
            if row is None or row["owner_id"] != owner_id:
                return False
            del self._projects[str(project_id)]
            for cid in [c for c, p in self._chat_project.items() if p == str(project_id)]:
                del self._chat_project[cid]       # like `on delete set null`
        return True

    def set_conversation_project(self, owner_id, conversation_id, project_id):
        self.chats._owned(owner_id, conversation_id)
        if project_id is not None:
            self._row(owner_id, project_id)
            self._chat_project[str(conversation_id)] = str(project_id)
        else:
            self._chat_project.pop(str(conversation_id), None)

    def get_conversation_project_id(self, owner_id, conversation_id):
        self.chats._owned(owner_id, conversation_id)
        return self._chat_project.get(str(conversation_id))

    def chat_project_map(self, owner_id, limit=200):
        mine = {str(c["conversation_id"]) for c in self.chats.list_conversations(owner_id, 100)}
        return {chat: project for chat, project in self._chat_project.items() if chat in mine and project}

    def list_project_conversations(self, owner_id, project_id, limit=50):
        self._row(owner_id, project_id)
        return [c for c in self.chats.list_conversations(owner_id, 100)
                if self._chat_project.get(str(c["conversation_id"])) == str(project_id)][:limit]
