"""Append-only, audit-grade trace store.

Every governance-relevant action in a run is recorded as an immutable event:
node transitions, gate decisions, policy checks, retries, rollbacks, approvals,
and replans. Events are the single source of truth for the observability
dashboard and the reliability metrics — nothing is computed that cannot be
traced back to an event here.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class AuditEvent:
    run_id: str
    seq: int
    ts: float
    event_type: str          # e.g. NODE_STARTED, GATE_BLOCKED, APPROVAL_GRANTED
    node_id: Optional[str]
    actor: str               # "orchestrator" | "agent:<name>" | "human" | "policy"
    detail: Dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AuditStore:
    """Ordered, append-only event log for a single run.

    Persists to ``<runs_root>/<run_id>/audit.jsonl`` so a completed run is fully
    reconstructable from disk (traceability requirement).
    """

    def __init__(self, run_id: str, path: Optional[Path] = None) -> None:
        self.run_id = run_id
        self._events: List[AuditEvent] = []
        self._seq = 0
        self._path = path
        self._lock = threading.RLock()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Fresh log per run.
            path.write_text("", encoding="utf-8")

    def record(
        self,
        event_type: str,
        *,
        node_id: Optional[str] = None,
        actor: str = "orchestrator",
        **detail: Any,
    ) -> AuditEvent:
        with self._lock:
            self._seq += 1
            event = AuditEvent(
                run_id=self.run_id,
                seq=self._seq,
                ts=time.time(),
                event_type=event_type,
                node_id=node_id,
                actor=actor,
                detail=detail,
            )
            self._events.append(event)
            if self._path is not None:
                with self._path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(event.to_dict()) + "\n")
            return event

    def seed(self, events: List[Dict[str, Any]]) -> None:
        """Reload prior events (used when rehydrating a paused run) so the
        resumed run's trail is continuous. New events append after these."""
        with self._lock:
            self._events = [
                AuditEvent(
                    run_id=e.get("run_id", self.run_id),
                    seq=e["seq"],
                    ts=e["ts"],
                    event_type=e["event_type"],
                    node_id=e.get("node_id"),
                    actor=e.get("actor", "orchestrator"),
                    detail=e.get("detail", {}),
                    event_id=e.get("event_id", uuid.uuid4().hex[:12]),
                )
                for e in events
            ]
            self._seq = max((e["seq"] for e in events), default=0)

    @property
    def events(self) -> List[AuditEvent]:
        return list(self._events)

    def by_node(self, node_id: str) -> List[AuditEvent]:
        return [e for e in self._events if e.node_id == node_id]

    def by_type(self, event_type: str) -> List[AuditEvent]:
        return [e for e in self._events if e.event_type == event_type]

    def to_list(self) -> List[Dict[str, Any]]:
        return [e.to_dict() for e in self._events]
