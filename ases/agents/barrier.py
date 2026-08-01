"""Barrier Agent — a fan-in synchronization point.

A barrier does no engineering work. It exists to make a parallel fan-out's
join explicit in the graph: it becomes runnable only once *every* branch it
depends on has succeeded, giving downstream nodes a single, clean dependency
instead of many. This mirrors Forge Studio's BARRIER nodes and makes the
parallel/synchronize structure legible on the dashboard and in the audit trail.
"""
from __future__ import annotations

from ases.agents.base import Agent, AgentContext, AgentResult


class BarrierAgent(Agent):
    is_barrier = True

    def __init__(self, name: str = "barrier") -> None:
        self.name = name
        self.role = "Synchronization barrier"

    def run(self, ctx: AgentContext) -> AgentResult:
        synced = sorted(ctx.upstream.keys())
        return AgentResult(
            status="success",
            outputs={"synchronized": synced},
            summary=f"Synchronized {len(ctx.upstream)} upstream branch(es).",
        )
