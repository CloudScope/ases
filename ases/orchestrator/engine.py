"""The orchestration engine.

This is the *critical differentiator*: a stateful, governed executor over an
explicit dependency DAG. It is deliberately NOT a linear task chain. Per run it:

- schedules nodes by dependency satisfaction (sequential *and* parallel paths),
- enforces per-node entry/exit **gates**,
- applies **policy guardrails** (security / compliance / change control),
- pauses at **human-approval** checkpoints for high-impact actions,
- performs **bounded retries**, per-node **rollback**, and **safe-stop**,
- **dynamically re-plans** when an agent's output invalidates downstream work,
- preserves cross-stage **context + decision lineage** in the memory store, and
- writes an **audit-grade** event for every governance action.

The engine owns all runtime state; agents and the DAG stay stateless/reusable.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ases.agents.base import AgentContext, AgentResult
from ases.audit.store import AuditStore
from ases.config import Settings, settings as default_settings
from ases.llm.provider import LLMProvider, get_provider
from ases.memory.store import MemoryStore
from ases.metrics.reliability import ReliabilityMetrics
from ases.orchestrator.dag import DAG, Node, NodeStatus
from ases.orchestrator.policy import PolicyEngine


@dataclass
class RunState:
    run_id: str
    requirement: str
    scenario: str
    dag_name: str
    status: str = "running"  # running|awaiting_approval|completed|halted
    awaiting: Optional[str] = None
    node_status: Dict[str, str] = field(default_factory=dict)
    node_attempts: Dict[str, int] = field(default_factory=dict)
    node_replans: Dict[str, int] = field(default_factory=dict)
    node_outputs: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    node_results: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    total_replans: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class Orchestrator:
    def __init__(
        self,
        dag: DAG,
        requirement: str,
        scenario: str,
        *,
        inputs: Optional[Dict[str, Any]] = None,
        run_id: Optional[str] = None,
        settings: Optional[Settings] = None,
        provider: Optional[LLMProvider] = None,
    ) -> None:
        self.dag = dag
        self.dag.validate()
        self.settings = settings or default_settings
        self.settings.ensure_dirs()
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.inputs = inputs or {}
        self.provider = provider or get_provider()
        self.policy = PolicyEngine()

        run_dir = self.settings.runs_root / self.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        self.run_dir = run_dir
        self.workspace = run_dir / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)

        self.audit = AuditStore(self.run_id, path=run_dir / "audit.jsonl")
        self.memory = MemoryStore(self.run_id, path=run_dir / "memory.json")
        self.approvals: Dict[str, Dict[str, Any]] = {}

        self.state = RunState(
            run_id=self.run_id,
            requirement=requirement,
            scenario=scenario,
            dag_name=dag.name,
            node_status={nid: NodeStatus.PENDING.value for nid in dag.nodes},
            node_attempts={nid: 0 for nid in dag.nodes},
            node_replans={nid: 0 for nid in dag.nodes},
        )

    # ================================================================= public
    def run(self) -> RunState:
        self.audit.record(
            "RUN_STARTED",
            scenario=self.state.scenario,
            requirement=self.state.requirement,
            nodes=len(self.dag),
            provider=self.provider.name,
        )
        self._loop()
        return self.state

    def resume(self) -> RunState:
        """Continue a run that was paused for a human-approval checkpoint.

        The paused approval node is reset to PENDING so it is re-scheduled and
        re-run — this time it sees the recorded human decision and resolves.
        """
        if self.state.status not in {"awaiting_approval", "running"}:
            return self.state
        awaiting = self.state.awaiting
        if awaiting and self.state.node_status.get(awaiting) == NodeStatus.WAITING_APPROVAL.value:
            self._set_status(awaiting, NodeStatus.PENDING)
        self.state.status = "running"
        self.state.awaiting = None
        self._loop()
        return self.state

    def submit_approval(
        self, node_id: str, decision: str, *, by: str = "human", note: str = ""
    ) -> None:
        """Record a human decision on an approval checkpoint (external actor)."""
        decision = decision.lower().strip()
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision must be 'approved' or 'rejected'")
        self.approvals[node_id] = {"decision": decision, "by": by, "note": note}
        self.audit.record(
            "APPROVAL_GRANTED" if decision == "approved" else "APPROVAL_REJECTED",
            node_id=node_id,
            actor="human" if by == "human" else by,
            note=note,
        )
        self._save()

    def metrics(self) -> ReliabilityMetrics:
        return ReliabilityMetrics.from_audit(self.audit, len(self.dag))

    def report(self) -> Dict[str, Any]:
        return build_report(self)

    # ================================================================ scheduling
    def _loop(self) -> None:
        while self.state.status == "running":
            self._propagate_skips()
            runnable = self._runnable_nodes()
            if not runnable:
                break
            for node in runnable:
                # Re-check: a prior node in this wave may have replanned/halted.
                if self.state.status != "running":
                    break
                if self.state.node_status[node.id] != NodeStatus.READY.value:
                    continue
                outcome = self._execute_node(node)
                if outcome in {"paused", "halted"}:
                    break
        self._finalize()

    def _propagate_skips(self) -> None:
        """Any PENDING node with a failed/skipped/rolled-back dependency is
        unreachable — mark it SKIPPED and cascade."""
        changed = True
        blocking = {
            NodeStatus.FAILED.value,
            NodeStatus.SKIPPED.value,
            NodeStatus.ROLLED_BACK.value,
        }
        while changed:
            changed = False
            for nid in self.dag.topological_order():
                if self.state.node_status[nid] != NodeStatus.PENDING.value:
                    continue
                node = self.dag.nodes[nid]
                if any(self.state.node_status[d] in blocking for d in node.depends_on):
                    self._set_status(nid, NodeStatus.SKIPPED)
                    self.audit.record(
                        "NODE_SKIPPED",
                        node_id=nid,
                        reason="unreachable due to upstream failure",
                    )
                    changed = True

    def _runnable_nodes(self) -> List[Node]:
        runnable: List[Node] = []
        for nid in self.dag.topological_order():
            if self.state.node_status[nid] != NodeStatus.PENDING.value:
                continue
            node = self.dag.nodes[nid]
            if all(
                self.state.node_status[d] == NodeStatus.SUCCEEDED.value
                for d in node.depends_on
            ):
                self._set_status(nid, NodeStatus.READY)
                runnable.append(node)
        return runnable

    # ============================================================ node execution
    def _execute_node(self, node: Node) -> str:
        """Returns 'succeeded' | 'failed' | 'paused' | 'halted'."""
        ctx = self._build_context(node)
        self._set_status(node.id, NodeStatus.RUNNING)
        self.audit.record(
            "NODE_STARTED",
            node_id=node.id,
            actor=f"agent:{node.agent.name}",
            phase=node.phase,
            iteration=self.state.node_replans[node.id],
        )

        # -- entry gate -------------------------------------------------------
        if node.entry_gate is not None:
            ok, reason = node.entry_gate(ctx)
            if not ok:
                self.audit.record("GATE_BLOCKED", node_id=node.id, gate="entry", reason=reason)
                return self._fail_node(node, ctx, f"entry gate blocked: {reason}")
            self.audit.record("GATE_PASSED", node_id=node.id, gate="entry")

        # -- policy pre-check (change control / autonomy) --------------------
        pre = self.policy.check_pre(node, ctx)
        for w in pre.warnings:
            self.audit.record("POLICY_WARN", node_id=node.id, actor="policy", detail=w)
        if not pre.allowed:
            for v in pre.violations:
                self.audit.record("POLICY_BLOCK", node_id=node.id, actor="policy", detail=v)
            return self._fail_node(node, ctx, "policy pre-check blocked", retryable=False)

        # -- human-approval auto-grant (unattended mode) ---------------------
        if getattr(node.agent, "is_approval", False):
            if node.id not in self.approvals:
                self.audit.record("APPROVAL_REQUESTED", node_id=node.id, actor="orchestrator")
                if self.settings.auto_approve:
                    self.approvals[node.id] = {
                        "decision": "approved",
                        "by": "human(auto)",
                        "note": "auto-approved in unattended mode",
                    }
                    self.audit.record(
                        "APPROVAL_GRANTED",
                        node_id=node.id,
                        actor="human",
                        note="auto-approved (ASES_AUTO_APPROVE)",
                    )
                else:
                    self._set_status(node.id, NodeStatus.WAITING_APPROVAL)
                    self.state.status = "awaiting_approval"
                    self.state.awaiting = node.id
                    self._save()
                    return "paused"

        # -- run agent with bounded retries ----------------------------------
        max_attempts = node.max_retries + 1
        result: Optional[AgentResult] = None
        for attempt in range(1, max_attempts + 1):
            self.state.node_attempts[node.id] = attempt
            try:
                result = node.agent.run(ctx)
            except Exception as exc:  # an agent crash is a failed attempt
                result = AgentResult(status="failure", error=f"{type(exc).__name__}: {exc}")

            if result.waiting:  # approval agent still waiting on a human decision
                self._set_status(node.id, NodeStatus.WAITING_APPROVAL)
                self.state.status = "awaiting_approval"
                self.state.awaiting = node.id
                self._save()
                return "paused"

            if result.ok:
                gate_ok, gate_reason = self._check_exit_gate(node, ctx, result)
                if not gate_ok:
                    self.audit.record(
                        "GATE_BLOCKED", node_id=node.id, gate="exit", reason=gate_reason
                    )
                    if attempt < max_attempts:
                        self.audit.record("NODE_RETRY", node_id=node.id, attempt=attempt,
                                          reason=f"exit gate: {gate_reason}")
                        continue
                    return self._fail_node(node, ctx, f"exit gate blocked: {gate_reason}")

                post = self.policy.check_post(node, ctx, result)
                for w in post.warnings:
                    self.audit.record("POLICY_WARN", node_id=node.id, actor="policy", detail=w)
                if not post.allowed:
                    for v in post.violations:
                        self.audit.record("POLICY_BLOCK", node_id=node.id, actor="policy", detail=v)
                    return self._fail_node(node, ctx, "policy post-check blocked", retryable=False)

                return self._succeed_node(node, ctx, result)

            # failure -> retry if budget remains
            if attempt < max_attempts:
                self.audit.record(
                    "NODE_RETRY", node_id=node.id, attempt=attempt, reason=result.error or "failure"
                )
                if self.settings.retry_base_delay_s:
                    time.sleep(self.settings.retry_base_delay_s * attempt)
                continue
            return self._fail_node(node, ctx, result.error or "agent reported failure")

        # Unreachable, but keep the type-checker happy.
        return self._fail_node(node, ctx, "exhausted attempts")

    def _check_exit_gate(self, node: Node, ctx: AgentContext, result: AgentResult):
        if node.exit_gate is None:
            return True, ""
        return node.exit_gate(ctx, result)

    # ---------------------------------------------------------------- outcomes
    def _succeed_node(self, node: Node, ctx: AgentContext, result: AgentResult) -> str:
        self._set_status(node.id, NodeStatus.SUCCEEDED)
        self.state.node_outputs[node.id] = result.outputs
        self.state.node_results[node.id] = result.to_dict()

        # Preserve cross-stage context + decision lineage.
        self.memory.put(f"outputs:{node.id}", result.outputs)
        for d in result.decisions:
            self.memory.record_decision(
                node.id, node.agent.name, d.get("summary", ""), d.get("rationale", ""),
                depends_on=node.depends_on,
            )
        self.audit.record(
            "NODE_SUCCEEDED",
            node_id=node.id,
            actor=f"agent:{node.agent.name}",
            confidence=result.confidence,
            artifacts=result.artifacts,
            risks=result.risks,
            open_questions=result.open_questions,
        )

        # Dynamic re-plan: agent asked to invalidate & re-run other nodes.
        if result.replan:
            self._apply_replan(node, result.replan)
        self._save()
        return "succeeded"

    def _fail_node(
        self, node: Node, ctx: AgentContext, reason: str, *, retryable: bool = True
    ) -> str:
        # Per-node rollback (undo partial work) before marking terminal.
        if node.rollback is not None:
            try:
                node.rollback(ctx)
                self.audit.record("NODE_ROLLED_BACK", node_id=node.id, reason=reason)
            except Exception as exc:  # rollback failures are audited, not fatal
                self.audit.record("ROLLBACK_ERROR", node_id=node.id, detail=str(exc))
        self._set_status(node.id, NodeStatus.FAILED)
        self.state.node_results[node.id] = AgentResult(
            status="failure", error=reason
        ).to_dict()
        self.audit.record("NODE_FAILED", node_id=node.id, reason=reason, retryable=retryable)
        self._save()

        if node.critical:
            self._safe_stop(f"critical node '{node.id}' failed: {reason}")
            return "halted"
        return "failed"

    def _safe_stop(self, reason: str) -> None:
        """Halt the run cleanly: stop scheduling and skip the remainder.

        Prior successful stages are preserved as valid checkpoints (documented
        trade-off) rather than cascade-rolled-back, so a human can inspect the
        partial outcome. Per-node rollback already ran on the failed node.
        """
        for nid in self.dag.topological_order():
            st = self.state.node_status[nid]
            if st in {NodeStatus.PENDING.value, NodeStatus.READY.value}:
                self._set_status(nid, NodeStatus.SKIPPED)
                self.audit.record("NODE_SKIPPED", node_id=nid, reason="safe-stop")
        self.state.status = "halted"
        self.audit.record("RUN_HALTED", reason=reason)
        self._save()

    def _apply_replan(self, source: Node, targets: List[str]) -> None:
        if self.state.total_replans >= self.settings.max_replans:
            self.audit.record(
                "REPLAN_SUPPRESSED",
                node_id=source.id,
                reason=f"replan budget ({self.settings.max_replans}) exhausted",
                targets=targets,
            )
            return
        # Reset each target and everything downstream of it back to PENDING.
        to_reset: List[str] = []
        for t in targets:
            if t not in self.dag.nodes:
                continue
            to_reset.append(t)
            to_reset.extend(self.dag.transitive_dependents(t))
        # Preserve topo order, dedupe.
        order = {nid: i for i, nid in enumerate(self.dag.topological_order())}
        to_reset = sorted(set(to_reset), key=lambda n: order[n])
        for nid in to_reset:
            self._set_status(nid, NodeStatus.PENDING)
            self.state.node_replans[nid] += 1
            self.state.node_attempts[nid] = 0
            self.state.node_outputs.pop(nid, None)
        self.state.total_replans += 1
        self.audit.record(
            "REPLAN",
            node_id=source.id,
            actor=f"agent:{source.agent.name}",
            targets=to_reset,
            replan_number=self.state.total_replans,
        )

    # ================================================================= helpers
    def _build_context(self, node: Node) -> AgentContext:
        # Give agents every completed node's outputs (blackboard model).
        upstream = {nid: out for nid, out in self.state.node_outputs.items()}
        return AgentContext(
            run_id=self.run_id,
            requirement=self.state.requirement,
            scenario=self.state.scenario,
            inputs=self.inputs,
            upstream=upstream,
            memory=self.memory,
            audit=self.audit,
            workspace=self.workspace,
            llm=self.provider,
            approvals=self.approvals,
            node_id=node.id,
            iteration=self.state.node_replans[node.id],
        )

    def _set_status(self, node_id: str, status: NodeStatus) -> None:
        self.state.node_status[node_id] = status.value
        self.state.updated_at = time.time()

    def _finalize(self) -> None:
        if self.state.status == "running":
            statuses = set(self.state.node_status.values())
            if statuses <= {NodeStatus.SUCCEEDED.value, NodeStatus.SKIPPED.value}:
                self.state.status = "completed"
            else:
                self.state.status = "completed"
            self.audit.record(
                "RUN_COMPLETED",
                status=self.state.status,
                succeeded=sum(
                    1 for s in self.state.node_status.values()
                    if s == NodeStatus.SUCCEEDED.value
                ),
            )
        self._save()
        # Persist the final report next to the run for offline inspection.
        (self.run_dir / "report.json").write_text(
            json.dumps(self.report(), indent=2, default=str), encoding="utf-8"
        )

    def _save(self) -> None:
        self.state.updated_at = time.time()
        (self.run_dir / "state.json").write_text(
            json.dumps(self.state.to_dict(), indent=2, default=str), encoding="utf-8"
        )


def build_report(orch: Orchestrator) -> Dict[str, Any]:
    """Assemble the Final Engineering Summary for a run."""
    state = orch.state
    results = state.node_results
    artifacts: List[str] = []
    risks: List[str] = []
    assumptions: List[str] = []
    open_questions: List[str] = []
    for nid in orch.dag.topological_order():
        res = results.get(nid, {})
        artifacts.extend(res.get("artifacts", []) or [])
        risks.extend(res.get("risks", []) or [])
        assumptions.extend(res.get("assumptions", []) or [])
        open_questions.extend(res.get("open_questions", []) or [])

    return {
        "run_id": state.run_id,
        "scenario": state.scenario,
        "requirement": state.requirement,
        "status": state.status,
        "provider": orch.provider.name,
        "dag": orch.dag.to_dict(),
        "node_status": state.node_status,
        "metrics": orch.metrics().to_dict(),
        "decision_lineage": orch.memory.lineage(),
        "artifacts": sorted(set(artifacts)),
        "risks": _dedupe(risks),
        "assumptions": _dedupe(assumptions),
        "open_questions": _dedupe(open_questions),
        "approvals": orch.approvals,
        "workspace": str(orch.workspace),
        "audit_events": orch.audit.to_list(),
    }


def _dedupe(items: List[str]) -> List[str]:
    seen: set = set()
    out: List[str] = []
    for it in items:
        if it not in seen:
            seen.add(it)
            out.append(it)
    return out


def run_pipeline(
    dag: DAG,
    requirement: str,
    scenario: str,
    *,
    inputs: Optional[Dict[str, Any]] = None,
    run_id: Optional[str] = None,
    settings: Optional[Settings] = None,
) -> Orchestrator:
    """Convenience: build an orchestrator, run to completion (or pause), return it."""
    orch = Orchestrator(
        dag, requirement, scenario, inputs=inputs, run_id=run_id, settings=settings
    )
    orch.run()
    return orch
