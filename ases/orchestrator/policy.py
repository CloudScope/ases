"""Policy guardrails: security, compliance, and change control.

The policy engine is the orchestrator's governance conscience. It runs *around*
every node — before execution (change-control / autonomy checks) and after
execution (security / compliance checks on produced artifacts). A hard
violation blocks the node (and, for critical nodes, halts the run) rather than
letting an unsafe artifact flow downstream.

These are deliberately conservative, auditable rules — not a substitute for the
Security & Validation *agent*, which performs deeper analysis. Policy is the
platform-level backstop; the agent is the domain-level reviewer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, List

if TYPE_CHECKING:  # avoid import cycle at runtime
    from ases.agents.base import AgentContext, AgentResult
    from ases.orchestrator.dag import Node

# Patterns that must never appear in generated artifacts.
_SECRET_PATTERNS = [
    re.compile(r"(?i)aws_secret_access_key\s*[=:]\s*['\"]?[A-Za-z0-9/+]{20,}"),
    re.compile(r"(?i)\b(password|passwd|pwd)\s*[=:]\s*['\"][^'\"]{3,}['\"]"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),                    # generic API keys
    re.compile(r"(?i)secret\s*[=:]\s*['\"][^'\"]{8,}['\"]"),
    re.compile(r"-----BEGIN (RSA |EC )?PRIVATE KEY-----"),
]
# Constructs that indicate an injection-prone or unsafe pattern.
_UNSAFE_CODE_PATTERNS = [
    (re.compile(r"\beval\s*\("), "use of eval()"),
    (re.compile(r"\bexec\s*\("), "use of exec()"),
    (re.compile(r"subprocess\.\w+\([^)]*shell\s*=\s*True"), "subprocess with shell=True"),
    (re.compile(r"(?i)verify\s*=\s*False"), "TLS verification disabled"),
]


@dataclass
class PolicyDecision:
    allowed: bool = True
    violations: List[str] = field(default_factory=list)   # hard blocks
    warnings: List[str] = field(default_factory=list)     # advisory

    def block(self, reason: str) -> None:
        self.allowed = False
        self.violations.append(reason)

    def warn(self, reason: str) -> None:
        self.warnings.append(reason)


class PolicyEngine:
    """Stateless evaluator; all inputs come from the node, context, and result."""

    # -- pre-execution: change control & autonomy boundaries ------------------
    def check_pre(self, node: "Node", ctx: "AgentContext") -> PolicyDecision:
        decision = PolicyDecision()

        # Change control: a high-impact node may only run once a human-approval
        # checkpoint that governs it has been recorded as granted.
        if node.high_impact:
            governing = _governing_approvals(node, ctx)
            if governing and not any(
                ctx.approvals.get(a, {}).get("decision") == "approved" for a in governing
            ):
                decision.block(
                    f"high-impact node '{node.id}' requires a granted approval "
                    f"from one of {governing}"
                )

        # Autonomy boundary: agents cannot approve their own high-impact work.
        for appr_node, appr in ctx.approvals.items():
            if appr.get("by", "").startswith("agent:"):
                decision.block(f"approval '{appr_node}' was self-granted by an agent")

        return decision

    # -- post-execution: security & compliance on artifacts -------------------
    def check_post(
        self, node: "Node", ctx: "AgentContext", result: "AgentResult"
    ) -> PolicyDecision:
        decision = PolicyDecision()
        for rel in result.artifacts:
            path = ctx.workspace / rel
            if not path.exists() or path.is_dir():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            for pat in _SECRET_PATTERNS:
                if pat.search(text):
                    decision.block(f"potential hardcoded secret in artifact '{rel}'")
                    break

            if rel.endswith(".py"):
                for pat, label in _UNSAFE_CODE_PATTERNS:
                    if pat.search(text):
                        decision.warn(f"unsafe construct ({label}) in '{rel}'")

        return decision


def _governing_approvals(node: "Node", ctx: "AgentContext") -> List[str]:
    """Approval node ids among this node's dependencies (upstream gates)."""
    # Approval nodes surface an 'approval' output; we detect them via context.
    return [dep for dep in ctx.upstream if dep in ctx.approvals]


def secret_scan(path: Path) -> List[str]:
    """Standalone helper used by the security agent to scan a directory tree."""
    findings: List[str] = []
    for file in sorted(path.rglob("*")):
        if file.is_dir() or file.suffix not in {".py", ".env", ".txt", ".cfg", ".ini", ".yaml", ".yml", ".json"}:
            continue
        try:
            text = file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for pat in _SECRET_PATTERNS:
            if pat.search(text):
                findings.append(f"possible secret in {file.name}")
                break
    return findings
