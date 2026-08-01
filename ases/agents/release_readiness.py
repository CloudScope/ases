"""Release Readiness Agent.

Aggregates the outputs of the pipeline into a go/no-go decision backed by an
explicit checklist. It is the last automated gate before the (human) release
approval — controlled autonomy: the agent recommends, the human decides.
"""
from __future__ import annotations

from typing import Dict, List

from ases.agents.base import Agent, AgentContext, AgentResult


class ReleaseReadinessAgent(Agent):
    name = "release-readiness"
    role = "Aggregates gates into a go/no-go readiness decision"

    def run(self, ctx: AgentContext) -> AgentResult:
        codegen = ctx.dep("codegen")
        testgen = ctx.dep("testgen")
        docs = ctx.dep("documentation")
        security = ctx.dep("security")

        checklist: List[Dict[str, object]] = [
            {"item": "Service code generated", "ok": bool(codegen.get("modules"))},
            {"item": "Tests authored", "ok": testgen.get("test_count", 0) > 0},
            {"item": "Docs authored", "ok": docs.get("endpoints_documented", 0) > 0},
            {"item": "No critical security findings", "ok": security.get("critical_count", 1) == 0},
            {"item": "Security review passed", "ok": bool(security.get("passed"))},
        ]
        blockers = [c["item"] for c in checklist if not c["ok"]]
        go = len(blockers) == 0

        return AgentResult(
            status="success" if go else "failure",
            error=None if go else f"release blocked: {blockers}",
            outputs={
                "go": go,
                "checklist": checklist,
                "blockers": blockers,
                "recommendation": "GO" if go else "NO-GO",
            },
            decisions=[
                self._decision(
                    f"Release readiness: {'GO' if go else 'NO-GO'}",
                    "Every gate (code, tests, docs, security) must be green before "
                    "the change is eligible for the human release approval.",
                )
            ],
            risks=[] if go else [f"Unresolved blocker: {b}" for b in blockers],
            confidence=0.95 if go else 0.6,
            summary=f"{sum(1 for c in checklist if c['ok'])}/{len(checklist)} checks passed"
            + (" — GO" if go else f" — NO-GO ({len(blockers)} blocker(s))"),
        )
