"""Human approval for connector tool calls that can change data."""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.agents.research.progress import emit_activity
from app.services import connector_service as svc
from app.services import host_approval

logger = logging.getLogger("research_agent.connectors")
TABLE = "mcp_approvals"
DECISIONS = {"allow": "allowed", "always": "always", "deny": "denied"}


def timeout_seconds() -> float:
    try:
        return max(5.0, float(os.getenv("MCP_APPROVAL_TIMEOUT_SECONDS", "120")))
    except ValueError:
        return 120.0


def preview_arguments(arguments: dict[str, Any]) -> str:
    """What the user is asked to approve: the arguments the model chose, capped and without line noise."""
    try:
        text = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = str(arguments)
    return text[:600]


class ApprovalGate:
    def __init__(self, owner_id: str, *, poll_seconds: float = 1.0, sleep: Callable[[float], None] = time.sleep):
        self.owner_id = owner_id
        self._poll = poll_seconds
        self._sleep = sleep

    def request(self, connector: dict[str, Any], tool: dict[str, Any], arguments: dict[str, Any], config: Any,
                call_id: str | None = None) -> str:
        """Returns 'allow', 'always' or 'deny'."""
        ttl = timeout_seconds()
        preview = preview_arguments(arguments)
        label = f"{connector['name']} · {tool['name']}"
        created = svc._client().table(TABLE).insert({
            "owner_id": self.owner_id, "connector_id": connector["id"], "tool": tool["name"], "args_preview": preview,
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat(),
        }).execute().data[0]
        approval_id = created["id"]
        activity = f"approval-{approval_id}"
        deadline = time.monotonic() + ttl
        outcome = "deny"
        while True:
            # Re-sent while waiting: keeps the card alive and lets a pressed Stop button unwind this wait (RunCancelled).
            emit_activity(config, activity_id=activity, stage="approval", title=f"Approval needed · {label}",
                          detail=f"This tool can change data. Arguments: {preview}", status="started",
                          tool=connector["name"], approval_id=approval_id,
                          call_id=call_id, tool_name=tool["name"], arguments=preview)
            row = (svc._client().table(TABLE).select("status").eq("id", approval_id).eq("owner_id", self.owner_id)
                   .limit(1).execute().data or [{}])[0]
            status = row.get("status", "pending")
            if status in ("allowed", "always"):
                outcome = "allow" if status == "allowed" else "always"
                break
            if status == "denied":
                break
            if time.monotonic() >= deadline:
                svc._client().table(TABLE).update({"status": "expired"}).eq("id", approval_id).eq("status", "pending").execute()
                break
            self._sleep(self._poll)
        if outcome == "always":
            svc.set_tool_always(self.owner_id, connector["id"], tool["name"])
        emit_activity(config, activity_id=activity, stage="approval",
                      title=f"{'Approved' if outcome != 'deny' else 'Not approved'} · {label}",
                      detail={"allow": "You allowed this call.", "always": "You allowed this tool from now on.",
                              "deny": "The call was skipped (denied or no answer)."}[outcome],
                      status="completed" if outcome != "deny" else "failed", tool=connector["name"], approval_id=approval_id,
                      call_id=call_id, tool_name=tool["name"], arguments=preview)
        return outcome


def decide(owner_id: str, approval_id: str, decision: str) -> str:
    """Record the user's answer. Only the owner's still-pending approval can be answered."""
    if decision not in DECISIONS:
        raise svc.ConnectorError("Unknown decision.")
    host_status = host_approval.try_decide(owner_id, approval_id, decision)   # approvals of the host_* tools live in memory
    if host_status == "gone":
        raise svc.ConnectorError("This approval is no longer waiting for an answer.")
    if host_status is not None:
        return host_status
    rows = (svc._client().table(TABLE).update({"status": DECISIONS[decision]}).eq("id", approval_id)
            .eq("owner_id", owner_id).eq("status", "pending").execute().data or [])
    if not rows:
        raise svc.ConnectorError("This approval is no longer waiting for an answer.")
    return DECISIONS[decision]
