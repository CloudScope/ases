"""Agent base types.

Agents are pure functions of an :class:`AgentContext` -> :class:`AgentResult`.
They never touch the DAG, retries, gates, or approvals — that governance lives
in the orchestrator. This separation keeps agents testable in isolation and
keeps the control plane (orchestration) independent of the work plane (agents).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ases.audit.store import AuditStore
from ases.llm.provider import LLMProvider
from ases.memory.store import MemoryStore


@dataclass
class AgentResult:
    status: str = "success"                      # "success" | "failure" | "waiting"
    outputs: Dict[str, Any] = field(default_factory=dict)
    artifacts: List[str] = field(default_factory=list)      # workspace-relative paths
    decisions: List[Dict[str, str]] = field(default_factory=list)  # {summary, rationale}
    risks: List[str] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    open_questions: List[str] = field(default_factory=list)  # ambiguities for humans
    replan: List[str] = field(default_factory=list)          # node ids to re-run
    confidence: float = 1.0
    summary: str = ""
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status == "success"

    @property
    def waiting(self) -> bool:
        return self.status == "waiting"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "outputs": self.outputs,
            "artifacts": self.artifacts,
            "decisions": self.decisions,
            "risks": self.risks,
            "assumptions": self.assumptions,
            "open_questions": self.open_questions,
            "replan": self.replan,
            "confidence": self.confidence,
            "summary": self.summary,
            "error": self.error,
        }


@dataclass
class AgentContext:
    run_id: str
    requirement: str
    scenario: str                                  # greenfield | brownfield | ambiguous
    inputs: Dict[str, Any]
    upstream: Dict[str, Dict[str, Any]]            # node_id -> that node's outputs
    memory: MemoryStore
    audit: AuditStore
    workspace: Path
    llm: LLMProvider
    approvals: Dict[str, Dict[str, Any]]           # node_id -> {decision, by, note}
    node_id: str = ""
    iteration: int = 0                             # replan iteration for this node

    def dep(self, node_id: str) -> Dict[str, Any]:
        """Outputs of a dependency node (empty dict if it did not run)."""
        return self.upstream.get(node_id, {})

    def write_artifact(self, rel_path: str, content: str) -> str:
        """Write a file into the run workspace and return its relative path."""
        target = self.workspace / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return rel_path


class Agent:
    """Base class for all specialist agents."""

    name: str = "agent"
    role: str = "Specialist agent"

    def run(self, ctx: AgentContext) -> AgentResult:  # pragma: no cover - abstract
        raise NotImplementedError

    # -- reasoning helper -----------------------------------------------------
    def reason(self, ctx: AgentContext, system: str, prompt: str) -> Optional[str]:
        """Best-effort LLM reasoning; ``None`` means 'use the deterministic path'."""
        return ctx.llm.complete(system, prompt)

    # -- small ergonomic helpers ---------------------------------------------
    def _decision(self, summary: str, rationale: str) -> Dict[str, str]:
        return {"summary": summary, "rationale": rationale}
