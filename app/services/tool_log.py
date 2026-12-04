"""Keeps the tool cards of one chat answer (web searches and connector calls) so they can be saved with the message."""
from __future__ import annotations

import threading
import time
from typing import Any

MAX_CARDS = 20
_TEXT_LIMITS = {"arguments": 600, "preview": 700}


class ToolCardLog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cards: dict[str, dict[str, Any]] = {}

    def add(self, event: dict[str, Any]) -> None:
        call_id = event.get("call_id")
        if not call_id:
            return
        key = str(call_id)
        with self._lock:
            card = self._cards.get(key)
            if card is None:
                if len(self._cards) >= MAX_CARDS:
                    return
                card = {"call_id": key, "tool_name": "tool", "tool": "", "arguments": "", "preview": "",
                        "state": "failed", "seconds": 0.0, "_start": time.monotonic(), "_run_start": None}
                self._cards[key] = card
            if event.get("tool_name"):
                card["tool_name"] = str(event["tool_name"])[:120]
            if event.get("tool"):
                card["tool"] = str(event["tool"])[:120]
            for field, limit in _TEXT_LIMITS.items():
                if event.get(field):
                    card[field] = str(event[field])[:limit]
            status = event.get("status")
            if event.get("stage") == "approval":
                card["state"] = "waiting" if status == "started" else "denied" if status == "failed" else "running"
                if card["state"] == "running":
                    card["_start"] = time.monotonic()
                return
            if status == "started" and card["_run_start"] is None:
                card["_run_start"] = time.monotonic()
            card["state"] = "done" if status == "completed" else "failed" if status == "failed" else "running"
            if card["state"] in {"done", "failed"}:
                card["seconds"] = round(time.monotonic() - (card["_run_start"] or card["_start"]), 1)

    def cards(self) -> list[dict[str, Any]]:
        """Final records. A call that never finished (stopped, or unanswered approval) is saved as not done."""
        with self._lock:
            out = []
            for card in self._cards.values():
                record = {k: v for k, v in card.items() if not k.startswith("_")}
                if record["state"] == "waiting":
                    record["state"] = "denied"
                elif record["state"] == "running":
                    record["state"] = "failed"
                out.append(record)
            return out
