"""Reliability metrics derived entirely from the audit trail.

Tracks the governance metrics the assignment calls for: success rate,
retry/rollback frequency, MTTR (mean time to recovery), and end-to-end latency.
Every number here is computed from :class:`~ases.audit.store.AuditEvent`s, so a
metric can always be traced back to the events that produced it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from ases.audit.store import AuditStore


@dataclass
class ReliabilityMetrics:
    total_nodes: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    retries: int = 0
    rollbacks: int = 0
    compensations: int = 0
    replans: int = 0
    approvals_requested: int = 0
    approvals_granted: int = 0
    approvals_rejected: int = 0
    policy_blocks: int = 0
    gate_blocks: int = 0
    end_to_end_latency_s: float = 0.0
    mttr_s: float = 0.0
    per_node_latency_s: Dict[str, float] = field(default_factory=dict)

    @property
    def success_rate(self) -> float:
        executed = self.succeeded + self.failed
        return (self.succeeded / executed) if executed else 0.0

    @property
    def retry_frequency(self) -> float:
        return (self.retries / self.total_nodes) if self.total_nodes else 0.0

    @property
    def rollback_frequency(self) -> float:
        return (self.rollbacks / self.total_nodes) if self.total_nodes else 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_nodes": self.total_nodes,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "skipped": self.skipped,
            "success_rate": round(self.success_rate, 4),
            "retries": self.retries,
            "retry_frequency": round(self.retry_frequency, 4),
            "rollbacks": self.rollbacks,
            "rollback_frequency": round(self.rollback_frequency, 4),
            "compensations": self.compensations,
            "replans": self.replans,
            "approvals_requested": self.approvals_requested,
            "approvals_granted": self.approvals_granted,
            "approvals_rejected": self.approvals_rejected,
            "policy_blocks": self.policy_blocks,
            "gate_blocks": self.gate_blocks,
            "mttr_s": round(self.mttr_s, 4),
            "end_to_end_latency_s": round(self.end_to_end_latency_s, 4),
            "per_node_latency_s": {k: round(v, 4) for k, v in self.per_node_latency_s.items()},
        }

    @classmethod
    def from_audit(cls, audit: AuditStore, node_count: int) -> "ReliabilityMetrics":
        events = audit.events
        m = cls(total_nodes=node_count)

        counters = {
            "NODE_SUCCEEDED": "succeeded",
            "NODE_FAILED": "failed",
            "NODE_SKIPPED": "skipped",
            "NODE_RETRY": "retries",
            "NODE_ROLLED_BACK": "rollbacks",
            "NODE_COMPENSATED": "compensations",
            "REPLAN": "replans",
            "APPROVAL_REQUESTED": "approvals_requested",
            "APPROVAL_GRANTED": "approvals_granted",
            "APPROVAL_REJECTED": "approvals_rejected",
            "POLICY_BLOCK": "policy_blocks",
            "GATE_BLOCKED": "gate_blocks",
        }
        for ev in events:
            attr = counters.get(ev.event_type)
            if attr:
                setattr(m, attr, getattr(m, attr) + 1)

        # Only count *terminal* node outcomes toward success rate: a node that
        # failed then recovered should count once, as a success.
        terminal: Dict[str, str] = {}
        for ev in events:
            if ev.event_type in {
                "NODE_SUCCEEDED", "NODE_FAILED", "NODE_SKIPPED", "NODE_COMPENSATED"
            } and ev.node_id:
                terminal[ev.node_id] = ev.event_type
        m.succeeded = sum(1 for v in terminal.values() if v == "NODE_SUCCEEDED")
        m.failed = sum(1 for v in terminal.values() if v == "NODE_FAILED")
        m.skipped = sum(1 for v in terminal.values() if v == "NODE_SKIPPED")

        # End-to-end latency: RUN_STARTED -> RUN_COMPLETED / RUN_HALTED.
        starts = [e for e in events if e.event_type == "RUN_STARTED"]
        ends = [e for e in events if e.event_type in {"RUN_COMPLETED", "RUN_HALTED"}]
        if starts and ends:
            m.end_to_end_latency_s = ends[-1].ts - starts[0].ts

        # Per-node latency: NODE_STARTED -> matching terminal event.
        node_starts: Dict[str, float] = {}
        for ev in events:
            if not ev.node_id:
                continue
            if ev.event_type == "NODE_STARTED":
                node_starts[ev.node_id] = ev.ts
            elif ev.event_type in {"NODE_SUCCEEDED", "NODE_FAILED", "NODE_SKIPPED"}:
                if ev.node_id in node_starts:
                    m.per_node_latency_s[ev.node_id] = ev.ts - node_starts[ev.node_id]

        m.mttr_s = _mean_time_to_recovery(events)
        return m


def _mean_time_to_recovery(events: List[Any]) -> float:
    """Average time from a node's first disruption to its eventual success.

    A disruption is a retry or a terminal failure — so both transient faults
    that recover via bounded retry and failures that recover via re-plan count.
    """
    onset: Dict[str, float] = {}
    recovery_times: List[float] = []
    for ev in events:
        if not ev.node_id:
            continue
        if ev.event_type in {"NODE_RETRY", "NODE_FAILED"} and ev.node_id not in onset:
            onset[ev.node_id] = ev.ts
        elif ev.event_type == "NODE_SUCCEEDED" and ev.node_id in onset:
            recovery_times.append(ev.ts - onset.pop(ev.node_id))
    if not recovery_times:
        return 0.0
    return sum(recovery_times) / len(recovery_times)
