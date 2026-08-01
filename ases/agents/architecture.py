"""Architecture & Design Agent.

Produces the component model, API/schema surface, data model, data flows, and
key decisions with trade-offs. In brownfield mode it reasons over the supplied
codebase map to identify impacted modules/services/APIs/data flows.
"""
from __future__ import annotations

from typing import Any, Dict, List

from ases.agents.base import Agent, AgentContext, AgentResult


class ArchitectureAgent(Agent):
    name = "architecture"
    role = "Designs components, APIs, data model, and data flows"

    def run(self, ctx: AgentContext) -> AgentResult:
        components = [
            {"name": "api", "responsibility": "FastAPI app: routing, validation, error handling"},
            {"name": "store", "responsibility": "Storage interface + in-memory impl + base62 codec"},
            {"name": "analytics", "responsibility": "Click capture and aggregation"},
            {"name": "ratelimit", "responsibility": "Per-client token-bucket limiter for writes"},
            {"name": "models", "responsibility": "Pydantic request/response schemas"},
        ]

        api_surface = [
            {"method": "POST", "path": "/shorten", "req": "ShortenRequest", "res": "ShortenResponse (201)"},
            {"method": "GET", "path": "/{code}", "req": "-", "res": "302 redirect / 404 / 410"},
            {"method": "GET", "path": "/analytics/{code}", "req": "-", "res": "AnalyticsResponse"},
            {"method": "GET", "path": "/healthz", "req": "-", "res": "{status: ok}"},
        ]

        data_model = {
            "Link": {
                "code": "str (base62, PK)",
                "long_url": "str",
                "created_at": "float (epoch)",
                "expires_at": "float | None",
                "clicks": "int",
                "last_access": "float | None",
            }
        }

        data_flows = [
            "Create: client -> /shorten -> validate URL -> ratelimit -> store.put -> return code",
            "Resolve: client -> /{code} -> store.get -> expiry check -> analytics.record -> 302",
            "Analyze: client -> /analytics/{code} -> store.get -> aggregate -> AnalyticsResponse",
        ]

        decisions = [
            self._decision(
                "Storage behind an interface (in-memory default)",
                "Keeps the prototype runnable with zero deps while allowing a "
                "drop-in Redis/SQL backend later without touching the API layer.",
            ),
            self._decision(
                "Base62 over a monotonic counter for codes",
                "Dense, collision-free, and shorter than random codes at low volume; "
                "trade-off: sequential codes are guessable — mitigated by not treating "
                "short codes as secrets.",
            ),
            self._decision(
                "Token-bucket rate limiting on writes only",
                "Protects against creation abuse without penalizing high-volume "
                "redirect traffic; trade-off: in-memory buckets don't span replicas.",
            ),
        ]

        impacted = self._impact_analysis(ctx)
        risks = [
            "In-memory store loses data on restart (acceptable for prototype).",
            "Rate-limit state is per-process; multi-replica deploys need shared state.",
        ]
        if impacted:
            risks.append(
                "Brownfield change touches redirect hot path — regression risk on latency."
            )

        note = self.reason(
            ctx,
            system="You are a principal engineer. One sentence.",
            prompt="Name the single biggest scalability risk of a URL shortener.",
        )

        outputs: Dict[str, Any] = {
            "components": components,
            "api_surface": api_surface,
            "data_model": data_model,
            "data_flows": data_flows,
            "key_decisions": [d["summary"] for d in decisions],
            "architecture_note": note or "",
        }
        if impacted:
            outputs["impacted_modules"] = impacted

        return AgentResult(
            status="success",
            outputs=outputs,
            decisions=decisions,
            risks=risks,
            assumptions=["Single-region, single-process deployment for the prototype."],
            confidence=0.9,
            summary=f"{len(components)} components, {len(api_surface)} endpoints"
            + (f", {len(impacted)} impacted modules" if impacted else ""),
        )

    def _impact_analysis(self, ctx: AgentContext) -> List[Dict[str, str]]:
        """Brownfield: map the requested change onto the existing codebase."""
        existing = ctx.inputs.get("existing_modules")
        if ctx.scenario != "brownfield" or not existing:
            return []
        impacted: List[Dict[str, str]] = []
        change = ctx.requirement.lower()
        for module in existing:
            name = module.get("name", "")
            reason = None
            if "analytic" in change and name in {"api", "store", "analytics"}:
                reason = "Analytics capture is invoked on the redirect path and persists counters."
            if "rate" in change and name in {"api", "ratelimit"}:
                reason = "Rate limiting wraps the write endpoint."
            if name == "api":
                reason = reason or "Routing layer wires the new module into request handling."
            if reason:
                impacted.append({"module": name, "reason": reason})
        return impacted
