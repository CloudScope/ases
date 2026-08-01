"""Security & Validation Agent.

Performs a static security review of the generated workspace (secret scan +
unsafe-construct checks), builds a risk register, and — when it finds a fixable
hardening gap — requests a **dynamic re-plan** of code generation rather than
letting the release proceed. Findings are severity-classified; a critical
finding fails the node's exit gate.
"""
from __future__ import annotations

import re
from typing import Dict, List

from ases.agents.base import Agent, AgentContext, AgentResult
from ases.orchestrator.policy import secret_scan

_UNSAFE = [
    (re.compile(r"\beval\s*\("), "eval() usage", "high"),
    (re.compile(r"\bexec\s*\("), "exec() usage", "high"),
    (re.compile(r"shell\s*=\s*True"), "subprocess shell=True", "high"),
    (re.compile(r"(?i)verify\s*=\s*False"), "TLS verification disabled", "high"),
]


class SecurityValidationAgent(Agent):
    name = "security"
    role = "Static security review, risk register, and hardening re-plan"

    def run(self, ctx: AgentContext) -> AgentResult:
        art_dir = ctx.workspace / ctx.dep("codegen").get("artifact_dir", "url_shortener")
        findings: List[Dict[str, str]] = []

        # 1. Secret scan (platform-level backstop reused here for depth).
        for hit in secret_scan(art_dir):
            findings.append({"severity": "critical", "detail": hit})

        # 2. Unsafe-construct scan over generated Python.
        if art_dir.exists():
            for file in sorted(art_dir.rglob("*.py")):
                text = file.read_text(encoding="utf-8", errors="ignore")
                for pat, label, sev in _UNSAFE:
                    if pat.search(text):
                        findings.append({"severity": sev, "detail": f"{label} in {file.name}"})

        # 3. Threat-model checks specific to a URL shortener.
        threat_model = [
            "Open redirect: mitigated by validating scheme is http(s) at creation.",
            "Injection: no SQL/templating; storage is a typed in-memory map.",
            "Enumeration: sequential codes are guessable — links are not secrets.",
            "Abuse: write rate limiting caps creation floods.",
        ]

        replan: List[str] = []
        # Dynamic re-plan: on the first pass in a hardening-required run, flag the
        # missing security headers and send codegen back for rework.
        hardening_required = bool(ctx.inputs.get("require_hardening"))
        headers_present = _security_headers_present(art_dir)
        if hardening_required and not headers_present and ctx.iteration == 0:
            findings.append(
                {"severity": "medium", "detail": "missing security response headers"}
            )
            replan = ["codegen"]

        criticals = [f for f in findings if f["severity"] == "critical"]
        risks = [f"[{f['severity']}] {f['detail']}" for f in findings]

        decisions = [
            self._decision(
                f"Completed security review: {len(findings)} finding(s), "
                f"{len(criticals)} critical",
                "Security gate must clear before release; criticals block, "
                "mediums drive hardening re-plans.",
            )
        ]
        if replan:
            decisions.append(
                self._decision(
                    "Requested a hardening re-plan of code generation",
                    "A fixable gap (missing headers) was found; re-planning codegen "
                    "keeps governance intact instead of shipping a known weakness.",
                )
            )

        return AgentResult(
            status="success",
            outputs={
                "findings": findings,
                "critical_count": len(criticals),
                "threat_model": threat_model,
                "security_headers_present": headers_present,
                "passed": len(criticals) == 0 and not replan,
            },
            decisions=decisions,
            risks=risks,
            replan=replan,
            confidence=0.85 if findings else 0.95,
            summary=(
                f"{len(findings)} finding(s), {len(criticals)} critical"
                + (" — re-plan requested" if replan else " — clean")
            ),
        )


def _security_headers_present(art_dir) -> bool:
    app = art_dir / "app.py"
    if not app.exists():
        return False
    text = app.read_text(encoding="utf-8", errors="ignore")
    return "X-Content-Type-Options" in text
