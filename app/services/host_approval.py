"""Allow / Deny approval for the host_* tools (writing files and running commands on the user's machine)."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from app.agents.research.progress import emit_activity

DECISIONS = {"allow": "allowed", "always": "allowed", "deny": "denied"}


def timeout_seconds() -> float:
    try:
        return max(5.0, min(600.0, float(os.getenv("HOST_APPROVAL_TIMEOUT_SECONDS", "120"))))
    except ValueError:
        return 120.0


def args_hash(tool: str, arguments: dict[str, Any]) -> str:
    payload = json.dumps({"tool": tool, "args": arguments}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Approval:
    """Proof that the user allowed exactly one action. Not reusable for any other arguments."""

    approval_id: str
    tool: str
    digest: str
    expires_at: float          # time.monotonic()

    def covers(self, tool: str, arguments: dict[str, Any]) -> bool:
        return tool == self.tool and args_hash(tool, arguments) == self.digest and time.monotonic() < self.expires_at


class _Entry:
    def __init__(self, owner_id: str, digest: str, expires_at: float):
        self.owner_id, self.digest, self.expires_at = owner_id, digest, expires_at
        self.status = "pending"
        self.event = threading.Event()


_LOCK = threading.Lock()
_PENDING: dict[str, _Entry] = {}


def try_decide(owner_id: str, approval_id: str, decision: str) -> str | None:
    """Called by connector_approval.decide before it looks in the database."""
    with _LOCK:
        entry = _PENDING.get(str(approval_id))
        if entry is None or entry.owner_id != str(owner_id):
            return None
        if entry.status != "pending" or time.monotonic() >= entry.expires_at or decision not in DECISIONS:
            return "gone"
        entry.status = DECISIONS[decision]
    entry.event.set()
    return entry.status


class HostApprovalGate:
    def __init__(self, owner_id: str, *, poll_seconds: float = 1.0, ttl: float | None = None):
        self.owner_id = str(owner_id)
        self._poll = poll_seconds
        self._ttl = ttl

    def request(self, tool: str, arguments: dict[str, Any], *, title: str, detail: str, config: Any = None,
                call_id: str | None = None, preview: str = "") -> Approval | None:
        """Show an Allow/Deny card and wait. Returns an Approval when the user allowed it, else None (denied or expired)."""
        ttl = self._ttl if self._ttl is not None else timeout_seconds()
        digest = args_hash(tool, arguments)
        approval_id = str(uuid.uuid4())
        expires_at = time.monotonic() + ttl
        entry = _Entry(self.owner_id, digest, expires_at)
        activity = f"approval-{approval_id}"
        with _LOCK:
            _PENDING[approval_id] = entry
        approved = False
        try:
            while True:
                # Re-sent while waiting: keeps the card alive and lets a pressed Stop button end this wait (RunCancelled).
                emit_activity(config, activity_id=activity, stage="approval", title=title, detail=detail, status="started",
                              tool="Host", approval_id=approval_id, call_id=call_id, tool_name=tool, arguments=preview[:600] or None)
                if entry.event.wait(self._poll):
                    break
                if time.monotonic() >= expires_at:
                    with _LOCK:
                        if entry.status == "pending":
                            entry.status = "expired"
                    break
            approved = entry.status == "allowed" and time.monotonic() < expires_at
        except BaseException:
            with _LOCK:
                entry.status = "withdrawn"
            raise
        finally:
            with _LOCK:
                _PENDING.pop(approval_id, None)
        emit_activity(config, activity_id=activity, stage="approval",
                      title=("Approved" if approved else "Not approved") + title.removeprefix("Approval needed"),
                      detail="You allowed this action." if approved else "The action was skipped (denied or no answer).",
                      status="completed" if approved else "failed", tool="Host", approval_id=approval_id,
                      call_id=call_id, tool_name=tool)
        return Approval(approval_id, tool, digest, expires_at) if approved else None
