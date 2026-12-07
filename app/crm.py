"""Lightweight CRM / task log persisted to outputs/events.jsonl.

Captures everything a call can produce besides an order: callback tasks,
complaints, human escalations, do-not-call requests and market insights.
In production this would write to the CRM / SFA system (Salesforce, DMS, etc.).
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path

from . import config

EVENT_TYPES = {"callback", "complaint", "escalation", "do_not_call", "market_insight", "call_outcome"}


class CRM:
    def __init__(self, path: Path | None = None):
        self.path = path or (config.OUTPUT_DIR / "events.jsonl")
        self._lock = threading.Lock()
        self.events: list[dict] = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        self.events.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue

    def log(self, event_type: str, retailer_id: str, call_id: str | None, **payload) -> dict:
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type {event_type}")
        ev = {
            "event_id": f"EV-{uuid.uuid4().hex[:8].upper()}",
            "event_type": event_type,
            "retailer_id": retailer_id,
            "call_id": call_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "status": "open",
            **payload,
        }
        with self._lock:
            self.events.append(ev)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return ev

    def for_call(self, call_id: str) -> list[dict]:
        return [e for e in self.events if e.get("call_id") == call_id]

    def pending_callbacks(self) -> list[dict]:
        return [e for e in self.events if e["event_type"] == "callback" and e.get("status") == "open"]

    def dnc_set(self) -> set[str]:
        return {e["retailer_id"] for e in self.events if e["event_type"] == "do_not_call"}

    def open_complaint_retailers(self) -> set[str]:
        return {e["retailer_id"] for e in self.events
                if e["event_type"] == "complaint" and e.get("status") == "open"}

    def recent_for_retailer(self, retailer_id: str, limit: int = 5) -> list[dict]:
        return [e for e in self.events if e["retailer_id"] == retailer_id][-limit:]
