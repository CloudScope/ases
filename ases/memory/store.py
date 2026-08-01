"""Memory & Context Store.

Preserves cross-stage context and decision lineage so that downstream agents
reason over upstream outputs rather than the raw prompt, and so that every
decision can be traced to the agent and rationale that produced it.

Two surfaces:
- ``context``: a namespaced key/value blackboard shared across agents.
- ``decisions``: an append-only lineage of engineering decisions with rationale.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class Decision:
    node_id: str
    agent: str
    summary: str
    rationale: str
    ts: float = field(default_factory=time.time)
    depends_on: List[str] = field(default_factory=list)  # decisions this builds on

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class MemoryStore:
    def __init__(self, run_id: str, path: Optional[Path] = None) -> None:
        self.run_id = run_id
        self._context: Dict[str, Any] = {}
        self._decisions: List[Decision] = []
        self._path = path
        self._lock = threading.RLock()

    # ---- context blackboard -------------------------------------------------
    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._context[key] = value
            self._flush()

    def get(self, key: str, default: Any = None) -> Any:
        return self._context.get(key, default)

    def update(self, values: Dict[str, Any]) -> None:
        with self._lock:
            self._context.update(values)
            self._flush()

    @property
    def context(self) -> Dict[str, Any]:
        return dict(self._context)

    # ---- decision lineage ---------------------------------------------------
    def record_decision(
        self,
        node_id: str,
        agent: str,
        summary: str,
        rationale: str,
        depends_on: Optional[List[str]] = None,
    ) -> Decision:
        with self._lock:
            decision = Decision(
                node_id=node_id,
                agent=agent,
                summary=summary,
                rationale=rationale,
                depends_on=depends_on or [],
            )
            self._decisions.append(decision)
            self._flush()
            return decision

    @property
    def decisions(self) -> List[Decision]:
        return list(self._decisions)

    def lineage(self) -> List[Dict[str, Any]]:
        return [d.to_dict() for d in self._decisions]

    # ---- persistence --------------------------------------------------------
    def _flush(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "run_id": self.run_id,
            "context": self._context,
            "decisions": [d.to_dict() for d in self._decisions],
        }
        self._path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    def snapshot(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "context": self.context,
            "decisions": self.lineage(),
        }

    def load(self, snapshot: Dict[str, Any]) -> None:
        """Restore context + decision lineage (used when rehydrating a run)."""
        with self._lock:
            self._context = dict(snapshot.get("context", {}))
            self._decisions = [
                Decision(
                    node_id=d["node_id"], agent=d["agent"], summary=d["summary"],
                    rationale=d["rationale"], ts=d.get("ts", time.time()),
                    depends_on=d.get("depends_on", []),
                )
                for d in snapshot.get("decisions", [])
            ]
