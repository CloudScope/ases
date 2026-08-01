"""Explicit dependency DAG with entry/exit gates.

The DAG is the *declaration* of the workflow: nodes (agents) and the edges
(dependencies) between them, plus per-node governance metadata (gates, retry
budget, rollback, criticality). It carries no runtime state — execution state
lives in the engine's :class:`~ases.orchestrator.engine.RunState`. This keeps a
workflow definition reusable across many runs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, Tuple

from ases.agents.base import Agent, AgentContext, AgentResult

# Gate signatures.
EntryGate = Callable[[AgentContext], Tuple[bool, str]]
ExitGate = Callable[[AgentContext, AgentResult], Tuple[bool, str]]
Rollback = Callable[[AgentContext], None]


class NodeStatus(str, Enum):
    PENDING = "pending"              # not yet eligible
    READY = "ready"                 # deps satisfied, awaiting scheduling
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"             # an upstream failure made this unreachable
    ROLLED_BACK = "rolled_back"     # per-node undo of its own partial work
    COMPENSATED = "compensated"     # saga-compensated after a downstream failure


class NodeType(str, Enum):
    COMPUTE = "compute"             # a normal agent step
    APPROVAL = "approval"           # human-in-the-loop checkpoint
    BARRIER = "barrier"             # fan-in synchronization point (no work)


# Terminal states a node cannot leave without an explicit replan/reset.
TERMINAL = {
    NodeStatus.SUCCEEDED, NodeStatus.FAILED, NodeStatus.SKIPPED,
    NodeStatus.ROLLED_BACK, NodeStatus.COMPENSATED,
}


@dataclass
class Node:
    id: str
    name: str
    agent: Agent
    depends_on: List[str] = field(default_factory=list)
    entry_gate: Optional[EntryGate] = None
    exit_gate: Optional[ExitGate] = None
    rollback: Optional[Rollback] = None       # undo this node's OWN partial work on failure
    compensate: Optional[Rollback] = None     # saga: undo committed work when a LATER node fails
    max_retries: int = 2
    critical: bool = True            # if True, terminal failure halts the run
    high_impact: bool = False        # policy metadata: gated change-control action
    side_effecting: bool = False     # produces durable side effects (saga candidate)
    node_type: NodeType = NodeType.COMPUTE
    parallel_group: Optional[str] = None  # informational grouping for the dashboard
    phase: str = ""                  # SDLC phase label (requirements, design, ...)

    def __post_init__(self) -> None:
        # Dedupe while preserving order.
        seen: set = set()
        self.depends_on = [d for d in self.depends_on if not (d in seen or seen.add(d))]


class DAGValidationError(ValueError):
    pass


class DAG:
    def __init__(self, name: str = "workflow") -> None:
        self.name = name
        self.nodes: Dict[str, Node] = {}
        self._order: Optional[List[str]] = None

    def add(self, node: Node) -> "DAG":
        if node.id in self.nodes:
            raise DAGValidationError(f"duplicate node id: {node.id}")
        self.nodes[node.id] = node
        self._order = None
        return self

    # -- structure ------------------------------------------------------------
    def validate(self) -> None:
        for node in self.nodes.values():
            for dep in node.depends_on:
                if dep not in self.nodes:
                    raise DAGValidationError(
                        f"node '{node.id}' depends on unknown node '{dep}'"
                    )
        # Cycle detection via Kahn's algorithm; also caches a topological order.
        self._order = self._topological_order()

    def _topological_order(self) -> List[str]:
        indegree: Dict[str, int] = {nid: 0 for nid in self.nodes}
        for node in self.nodes.values():
            for _ in node.depends_on:
                indegree[node.id] += 1
        # Stable ordering: process ready nodes in insertion order.
        ready = [nid for nid in self.nodes if indegree[nid] == 0]
        order: List[str] = []
        while ready:
            nid = ready.pop(0)
            order.append(nid)
            for other in self.nodes.values():
                if nid in other.depends_on:
                    indegree[other.id] -= 1
                    if indegree[other.id] == 0:
                        ready.append(other.id)
        if len(order) != len(self.nodes):
            remaining = set(self.nodes) - set(order)
            raise DAGValidationError(f"cycle detected involving: {sorted(remaining)}")
        return order

    def topological_order(self) -> List[str]:
        if self._order is None:
            self.validate()
        return list(self._order or [])

    def dependents(self, node_id: str) -> List[str]:
        """Direct dependents of a node."""
        return [n.id for n in self.nodes.values() if node_id in n.depends_on]

    def transitive_dependents(self, node_id: str) -> List[str]:
        """All downstream nodes reachable from ``node_id`` (for replan/skip)."""
        result: List[str] = []
        frontier = [node_id]
        seen: set = {node_id}
        while frontier:
            current = frontier.pop()
            for dep in self.dependents(current):
                if dep not in seen:
                    seen.add(dep)
                    result.append(dep)
                    frontier.append(dep)
        # Return in topological order for deterministic re-execution.
        order = {nid: i for i, nid in enumerate(self.topological_order())}
        return sorted(result, key=lambda n: order.get(n, 0))

    def __len__(self) -> int:
        return len(self.nodes)

    def to_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "nodes": [
                {
                    "id": n.id,
                    "name": n.name,
                    "phase": n.phase,
                    "agent": n.agent.name,
                    "type": n.node_type.value,
                    "depends_on": n.depends_on,
                    "high_impact": n.high_impact,
                    "side_effecting": n.side_effecting,
                    "critical": n.critical,
                    "max_retries": n.max_retries,
                    "parallel_group": n.parallel_group,
                }
                for n in self.nodes.values()
            ],
        }
