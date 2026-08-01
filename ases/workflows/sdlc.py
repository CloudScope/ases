"""The end-to-end SDLC workflow as an explicit dependency DAG.

Shape (─▶ dependency, ‖ parallel wave):

    requirements ─▶ planning ─▶ architecture ─▶ approve_design ─▶ codegen ─┐
                                                                            ├─▶ testgen ‖
                                                                            ├─▶ documentation ‖
                                                                            └─▶ security
                                              testgen+documentation+security ─▶ release_readiness ─▶ approve_release

Governance wired into the graph:
- ``approve_design`` and ``approve_release`` are human-approval checkpoints.
- ``codegen`` is a high-impact, change-controlled node (policy requires the
  design approval to be granted before it runs) with a rollback handler.
- entry/exit gates enforce per-stage quality preconditions and postconditions.
- ``testgen``/``documentation``/``security`` form a parallel wave synchronized at
  ``release_readiness``.
"""
from __future__ import annotations

from typing import Tuple

from ases.agents import (
    ArchitectureAgent,
    BarrierAgent,
    CodeGenerationAgent,
    DocumentationAgent,
    HumanApprovalAgent,
    PlanningAgent,
    ReleaseReadinessAgent,
    RequirementAnalysisAgent,
    SecurityValidationAgent,
    TestGenerationAgent,
)
from ases.agents.base import AgentContext, AgentResult
from ases.agents.codegen import rollback_codegen
from ases.orchestrator.dag import DAG, Node, NodeType


# ----------------------------------------------------------------- gate helpers
def _gate_requirements(ctx: AgentContext, res: AgentResult) -> Tuple[bool, str]:
    if res.outputs.get("functional_requirements"):
        return True, ""
    return False, "no functional requirements produced"


def _gate_architecture(ctx: AgentContext, res: AgentResult) -> Tuple[bool, str]:
    if res.outputs.get("components") and res.outputs.get("api_surface"):
        return True, ""
    return False, "architecture missing components or API surface"


def _entry_codegen(ctx: AgentContext) -> Tuple[bool, str]:
    if ctx.dep("architecture").get("components"):
        return True, ""
    return False, "architecture not available"


def _gate_codegen(ctx: AgentContext, res: AgentResult) -> Tuple[bool, str]:
    entry = res.outputs.get("entrypoint")
    if res.outputs.get("modules") and entry and (ctx.workspace / entry).exists():
        return True, ""
    return False, "codegen did not produce an on-disk entrypoint"


def _gate_testgen(ctx: AgentContext, res: AgentResult) -> Tuple[bool, str]:
    if res.outputs.get("test_count", 0) > 0:
        return True, ""
    return False, "no tests generated"


def _gate_security(ctx: AgentContext, res: AgentResult) -> Tuple[bool, str]:
    if res.outputs.get("critical_count", 0) == 0:
        return True, ""
    return False, f"{res.outputs.get('critical_count')} critical security finding(s)"


def _gate_release(ctx: AgentContext, res: AgentResult) -> Tuple[bool, str]:
    if res.outputs.get("go"):
        return True, ""
    return False, f"release blocked: {res.outputs.get('blockers')}"


# ----------------------------------------------------------------- DAG builder
def build_sdlc_dag(max_retries: int = 2) -> DAG:
    dag = DAG(name="sdlc")

    dag.add(Node(
        id="requirements", name="Requirement Analysis", phase="requirements",
        agent=RequirementAnalysisAgent(), depends_on=[],
        exit_gate=_gate_requirements, max_retries=max_retries,
    ))
    dag.add(Node(
        id="planning", name="Planning & Decomposition", phase="planning",
        agent=PlanningAgent(), depends_on=["requirements"], max_retries=max_retries,
    ))
    dag.add(Node(
        id="architecture", name="Architecture & Design", phase="design",
        agent=ArchitectureAgent(), depends_on=["requirements", "planning"],
        exit_gate=_gate_architecture, max_retries=max_retries,
    ))
    dag.add(Node(
        id="approve_design", name="Human Approval — Design", phase="governance",
        agent=HumanApprovalAgent(
            "approve-design",
            "Approve the architecture and any assumptions before implementation?",
            surfaces=["requirements", "architecture"],
        ),
        node_type=NodeType.APPROVAL,
        depends_on=["architecture"], critical=True, max_retries=0,
    ))
    dag.add(Node(
        id="codegen", name="Code Generation", phase="implementation",
        agent=CodeGenerationAgent(), depends_on=["approve_design"],
        entry_gate=_entry_codegen, exit_gate=_gate_codegen,
        # rollback = undo its own failure; compensate = saga-undo if a LATER
        # node (e.g. security/release) fails after codegen already committed code.
        rollback=rollback_codegen, compensate=rollback_codegen, side_effecting=True,
        high_impact=True, max_retries=max_retries,
    ))
    dag.add(Node(
        id="testgen", name="Test Generation", phase="testing",
        agent=TestGenerationAgent(), depends_on=["codegen"],
        exit_gate=_gate_testgen, max_retries=max_retries, parallel_group="verify",
    ))
    dag.add(Node(
        id="documentation", name="Documentation", phase="documentation",
        agent=DocumentationAgent(), depends_on=["codegen"],
        max_retries=max_retries, parallel_group="verify",
    ))
    dag.add(Node(
        id="security", name="Security & Validation", phase="security",
        agent=SecurityValidationAgent(), depends_on=["codegen"],
        exit_gate=_gate_security, max_retries=max_retries, parallel_group="verify",
    ))
    dag.add(Node(
        id="verify_barrier", name="Verify Synchronization Barrier", phase="verification",
        agent=BarrierAgent("verify-barrier"), node_type=NodeType.BARRIER,
        depends_on=["testgen", "documentation", "security"], critical=True,
    ))
    dag.add(Node(
        id="release_readiness", name="Release Readiness", phase="release",
        agent=ReleaseReadinessAgent(),
        depends_on=["verify_barrier"],
        exit_gate=_gate_release, max_retries=max_retries,
    ))
    dag.add(Node(
        id="approve_release", name="Human Approval — Release", phase="governance",
        agent=HumanApprovalAgent(
            "approve-release",
            "Approve release of the generated service?",
            surfaces=["release_readiness", "security"],
        ),
        node_type=NodeType.APPROVAL,
        depends_on=["release_readiness"], high_impact=True, critical=True, max_retries=0,
    ))

    dag.validate()
    return dag
