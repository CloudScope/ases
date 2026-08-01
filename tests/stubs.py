"""Reusable stub agents for orchestrator tests."""
from __future__ import annotations

from typing import Callable, List, Optional

from ases.agents.base import Agent, AgentContext, AgentResult


class OkAgent(Agent):
    def __init__(self, name: str, outputs: Optional[dict] = None) -> None:
        self.name = name
        self._outputs = outputs or {"ok": True}

    def run(self, ctx: AgentContext) -> AgentResult:
        return AgentResult(status="success", outputs=dict(self._outputs), summary=f"{self.name} ok")


class FailAgent(Agent):
    """Always fails (exhausts retries)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.calls = 0

    def run(self, ctx: AgentContext) -> AgentResult:
        self.calls += 1
        return AgentResult(status="failure", error="always fails")


class FlakyAgent(Agent):
    """Fails ``fail_times`` then succeeds — exercises bounded retries + MTTR."""

    def __init__(self, name: str, fail_times: int = 1) -> None:
        self.name = name
        self.fail_times = fail_times
        self.calls = 0

    def run(self, ctx: AgentContext) -> AgentResult:
        self.calls += 1
        if self.calls <= self.fail_times:
            return AgentResult(status="failure", error=f"transient #{self.calls}")
        return AgentResult(status="success", outputs={"recovered_after": self.calls})


class ReplanAgent(Agent):
    """Requests a re-plan of ``target`` on its first execution only."""

    def __init__(self, name: str, target: str) -> None:
        self.name = name
        self.target = target

    def run(self, ctx: AgentContext) -> AgentResult:
        replan = [self.target] if ctx.iteration == 0 else []
        return AgentResult(status="success", outputs={"iteration": ctx.iteration}, replan=replan)


class RollbackTracker:
    """Records rollback invocations for assertions."""

    def __init__(self) -> None:
        self.calls: List[str] = []

    def handler(self, name: str) -> Callable[[AgentContext], None]:
        def _rollback(ctx: AgentContext) -> None:
            self.calls.append(name)
        return _rollback
