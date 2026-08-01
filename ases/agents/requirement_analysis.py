"""Requirement Analysis Agent.

Interprets intent, surfaces ambiguity, and normalizes a possibly-vague request
into a clear engineering problem (functional + non-functional requirements,
constraints, assumptions, acceptance criteria, and explicit open questions).
"""
from __future__ import annotations

import re
from typing import Dict, List

from ases.agents.base import Agent, AgentContext, AgentResult

# Signals that a requirement is under-specified.
_AMBIGUITY_SIGNALS = {
    "scale": "What target throughput/latency and data volume define 'scale'?",
    "scalable": "What target throughput/latency and data volume define 'scalable'?",
    "fast": "What p95 latency budget counts as 'fast'?",
    "better": "'Better' along which axis — latency, reliability, cost, or UX?",
    "improve": "Which measurable metric should 'improve', and by how much?",
    "secure": "Which threat model / compliance regime defines 'secure'?",
    "robust": "Which failure modes must be tolerated to be 'robust'?",
    "many": "What concrete volume does 'many' mean (per second / per day)?",
    "soon": "What is the hard deadline behind 'soon'?",
}


class RequirementAnalysisAgent(Agent):
    name = "requirement-analysis"
    role = "Interprets intent, flags ambiguity, normalizes the engineering problem"

    def run(self, ctx: AgentContext) -> AgentResult:
        text = ctx.requirement.strip()
        lower = text.lower()

        open_questions = self._detect_ambiguities(lower)
        functional = self._functional_reqs(lower)
        non_functional = self._non_functional_reqs(lower)
        constraints = self._constraints(ctx)
        assumptions = self._assumptions(ctx, open_questions)
        acceptance = self._acceptance_criteria(functional)

        normalized = (
            f"Build/evolve a URL shortener service ({ctx.scenario}) that satisfies "
            f"{len(functional)} functional and {len(non_functional)} non-functional "
            f"requirements with clear acceptance criteria."
        )

        # Optional LLM enrichment (never load-bearing).
        note = self.reason(
            ctx,
            system="You are a senior requirements analyst. Be concise.",
            prompt=f"Summarize risks in one sentence for this requirement:\n{text}",
        )

        confidence = 0.6 if open_questions else 0.95
        decisions = [
            self._decision(
                "Normalized the requirement into a structured engineering problem",
                "Downstream agents must reason over explicit requirements, not raw prose.",
            )
        ]
        if open_questions:
            decisions.append(
                self._decision(
                    "Flagged ambiguities and proceeded on stated assumptions",
                    "Controlled autonomy: proceed with defaults but escalate the "
                    "open questions to the human-approval checkpoint.",
                )
            )

        return AgentResult(
            status="success",
            outputs={
                "normalized_problem": normalized,
                "functional_requirements": functional,
                "non_functional_requirements": non_functional,
                "constraints": constraints,
                "acceptance_criteria": acceptance,
                "analysis_note": note or "",
                "ambiguity_count": len(open_questions),
            },
            decisions=decisions,
            assumptions=assumptions,
            open_questions=open_questions,
            risks=(
                ["Requirement is under-specified; assumptions may not match intent."]
                if open_questions
                else []
            ),
            confidence=confidence,
            summary=(
                f"{len(functional)} functional / {len(non_functional)} non-functional "
                f"requirements, {len(open_questions)} open question(s)."
            ),
        )

    # ------------------------------------------------------------------ detail
    def _detect_ambiguities(self, lower: str) -> List[str]:
        found: List[str] = []
        for word, question in _AMBIGUITY_SIGNALS.items():
            if re.search(rf"\b{re.escape(word)}\b", lower) and question not in found:
                found.append(question)
        return found

    def _functional_reqs(self, lower: str) -> List[str]:
        reqs = [
            "Shorten a long URL into a compact, unique short code.",
            "Redirect a short code to its original URL.",
            "Reject invalid or unsafe URLs at creation time.",
        ]
        if "analytic" in lower or "track" in lower or "click" in lower or "stat" in lower:
            reqs.append("Record and expose per-code click analytics.")
        else:
            reqs.append("Expose per-code click analytics (implied by 'analytics').")
        if "custom" in lower or "alias" in lower:
            reqs.append("Allow user-provided custom aliases with collision handling.")
        if "expire" in lower or "ttl" in lower:
            reqs.append("Support optional link expiry (TTL).")
        return reqs

    def _non_functional_reqs(self, lower: str) -> List[str]:
        nfr = [
            "Reliability: redirects must return correct target or a clean 404.",
            "Security: validate input; no open-redirect or injection vectors.",
            "Observability: health endpoint and structured analytics.",
            "Maintainability: modular, testable design with unit + integration tests.",
        ]
        if "rate" in lower or "abuse" in lower or "scale" in lower or "scalable" in lower:
            nfr.append("Abuse resistance: per-client rate limiting on writes.")
        return nfr

    def _constraints(self, ctx: AgentContext) -> List[str]:
        constraints = [
            "Prototype scope: single-process service with a swappable storage layer.",
            "Python 3.10+ / FastAPI stack for consistency with the platform.",
        ]
        if ctx.scenario == "brownfield":
            constraints.append(
                "Must integrate with the existing service without breaking public APIs."
            )
        return constraints

    def _assumptions(self, ctx: AgentContext, open_questions: List[str]) -> List[str]:
        assumptions = [
            "Short codes are base62 over a monotonic counter (dense, collision-free).",
            "In-memory storage is acceptable for the prototype; interface is swappable.",
        ]
        if open_questions:
            assumptions.append(
                "In the absence of explicit targets, assume ~100 req/s and <50ms p95 "
                "for redirects as working defaults (to be confirmed at approval)."
            )
        return assumptions

    def _acceptance_criteria(self, functional: List[str]) -> List[str]:
        return [
            "POST /shorten returns a short code for a valid URL (201).",
            "GET /{code} 302-redirects to the original URL.",
            "GET /{code} returns 404 for unknown codes.",
            "POST /shorten rejects non-http(s) URLs with 422.",
            "GET /analytics/{code} returns click count and metadata.",
        ]
