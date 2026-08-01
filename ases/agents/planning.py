"""Planning & Decomposition Agent.

Converts the normalized requirement into an ordered set of actionable tasks with
explicit dependencies and sequencing — the work breakdown the SDLC DAG realizes.
"""
from __future__ import annotations

from typing import Dict, List

from ases.agents.base import Agent, AgentContext, AgentResult


class PlanningAgent(Agent):
    name = "planning"
    role = "Decomposes requirements into sequenced, dependency-aware tasks"

    def run(self, ctx: AgentContext) -> AgentResult:
        req = ctx.dep("requirements")
        functional = req.get("functional_requirements", [])
        nfr = req.get("non_functional_requirements", [])

        tasks: List[Dict] = [
            {"id": "T1", "title": "Define storage interface + base62 codec", "phase": "design", "depends_on": []},
            {"id": "T2", "title": "Implement shorten + redirect endpoints", "phase": "impl", "depends_on": ["T1"]},
            {"id": "T3", "title": "Add URL validation & error handling", "phase": "impl", "depends_on": ["T2"]},
            {"id": "T4", "title": "Implement analytics capture + endpoint", "phase": "impl", "depends_on": ["T2"]},
            {"id": "T5", "title": "Add per-client rate limiting on writes", "phase": "impl", "depends_on": ["T2"]},
            {"id": "T6", "title": "Author unit + integration tests", "phase": "test", "depends_on": ["T3", "T4", "T5"]},
            {"id": "T7", "title": "Write API docs + setup guide", "phase": "docs", "depends_on": ["T2"]},
            {"id": "T8", "title": "Security review + release readiness", "phase": "release", "depends_on": ["T6", "T7"]},
        ]

        # Scenario-specific sequencing notes.
        if ctx.scenario == "brownfield":
            sequencing = (
                "Brownfield: land analytics (T4) and rate limiting (T5) as additive "
                "modules behind the existing endpoints; keep T2's public contract stable."
            )
        elif ctx.scenario == "ambiguous":
            sequencing = (
                "Ambiguous: sequence a thin vertical slice (T1->T2->T3) first to de-risk, "
                "defer T4/T5 pending the open-question resolution at the approval gate."
            )
        else:
            sequencing = (
                "Greenfield: build the storage/codec foundation (T1) first; T4 and T5 are "
                "independent and parallelizable once T2 lands."
            )

        parallelizable = [["T4", "T5"], ["T7"]]

        note = self.reason(
            ctx,
            system="You are a delivery lead. One sentence only.",
            prompt=f"State the top sequencing risk for tasks: {[t['title'] for t in tasks]}",
        )

        return AgentResult(
            status="success",
            outputs={
                "tasks": tasks,
                "sequencing_rationale": sequencing,
                "parallelizable": parallelizable,
                "critical_path": ["T1", "T2", "T3", "T6", "T8"],
                "planning_note": note or "",
            },
            decisions=[
                self._decision(
                    "Produced an 8-task work breakdown with explicit dependencies",
                    "Decomposition with sequencing enables parallel execution and gated "
                    "progress rather than linear chaining.",
                ),
                self._decision(
                    f"Adopted {ctx.scenario} sequencing strategy",
                    sequencing,
                ),
            ],
            assumptions=["Estimates omitted for the prototype; sequencing is the focus."],
            confidence=0.9,
            summary=f"{len(tasks)} tasks; critical path T1→T2→T3→T6→T8.",
        )
