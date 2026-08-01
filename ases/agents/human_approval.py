"""Human Approval Agent.

Realizes the human-in-the-loop checkpoint as a first-class DAG node. It performs
no work of its own — it gates the run on a recorded human decision:

- decision "approved"  -> node succeeds, downstream proceeds
- decision "rejected"  -> node fails, triggering safe-stop / rollback
- no decision yet      -> node returns ``waiting``; the orchestrator pauses the
                          run until a decision arrives (or auto-approves in
                          unattended mode).

The autonomy boundary is enforced by policy: an agent may never self-approve.
"""
from __future__ import annotations

from typing import List

from ases.agents.base import Agent, AgentContext, AgentResult


class HumanApprovalAgent(Agent):
    is_approval = True

    def __init__(self, name: str, prompt: str, surfaces: List[str] | None = None) -> None:
        self.name = name
        self.role = "Human approval checkpoint"
        self.prompt = prompt
        # Which upstream node ids to surface to the reviewer for context.
        self.surfaces = surfaces or []

    def run(self, ctx: AgentContext) -> AgentResult:
        decision = ctx.approvals.get(ctx.node_id, {})
        verdict = decision.get("decision")

        # Gather the context a human reviewer needs to decide.
        surfaced = {
            nid: {
                "summary": ctx.dep(nid).get("summary")
                or ", ".join(ctx.dep(nid).get("open_questions", []))
                or "(no summary)",
                "risks": ctx.dep(nid).get("risks", []),
                "open_questions": ctx.dep(nid).get("open_questions", []),
            }
            for nid in self.surfaces
        }

        if verdict is None:
            return AgentResult(
                status="waiting",
                outputs={"prompt": self.prompt, "surfaced": surfaced},
                summary=f"Awaiting human decision: {self.prompt}",
            )

        if verdict == "approved":
            return AgentResult(
                status="success",
                outputs={
                    "decision": "approved",
                    "by": decision.get("by", "human"),
                    "note": decision.get("note", ""),
                    "surfaced": surfaced,
                },
                decisions=[
                    self._decision(
                        f"Human approved: {self.prompt}",
                        f"Approved by {decision.get('by', 'human')}. "
                        + (decision.get("note") or "Proceeding under human oversight."),
                    )
                ],
                summary=f"Approved by {decision.get('by', 'human')}.",
            )

        return AgentResult(
            status="failure",
            error=f"human rejected: {self.prompt}",
            outputs={"decision": "rejected", "by": decision.get("by", "human")},
            decisions=[
                self._decision(
                    f"Human rejected: {self.prompt}",
                    decision.get("note") or "Rejected; safe-stopping the pipeline.",
                )
            ],
            summary="Rejected by human reviewer.",
        )
