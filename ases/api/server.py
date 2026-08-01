"""FastAPI control plane + observability dashboard.

Exposes the platform over HTTP so runs can be launched, inspected, and approved
from the dashboard:

    POST /api/runs                       start a scenario run
    GET  /api/runs                       list runs (active + persisted)
    GET  /api/runs/{id}                  full run report (DAG, metrics, lineage)
    GET  /api/runs/{id}/audit            audit trail
    POST /api/runs/{id}/approvals/{node} submit a human approval decision
    GET  /                               observability dashboard (HTML)
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ases.config import settings  # noqa: E402
from ases.orchestrator.engine import Orchestrator  # noqa: E402
from ases.workflows.sdlc import build_sdlc_dag  # noqa: E402
from scenarios import SCENARIOS, get_scenario  # noqa: E402

_DASHBOARD = Path(__file__).resolve().parent / "dashboard.html"


class RunManager:
    """Orchestrator registry.

    Backend-aware: with a durable backend (AWS) it survives process/invocation
    boundaries by reading from and rehydrating out of DynamoDB + S3. Without one
    (local dev) it uses the in-process cache plus on-disk reports.
    """

    def __init__(self) -> None:
        self._active: Dict[str, Orchestrator] = {}
        from ases.persistence import get_backend
        self.backend = get_backend(settings)

    def start(self, scenario: str, *, auto_approve: bool = True) -> Orchestrator:
        spec = get_scenario(scenario)
        run_settings = replace(settings, auto_approve=auto_approve)
        dag = build_sdlc_dag(max_retries=run_settings.default_max_retries)
        orch = Orchestrator(
            dag,
            spec["requirement"],
            spec["scenario"],
            inputs=spec.get("inputs", {}),
            settings=run_settings,
        )
        orch.run()
        self._active[orch.run_id] = orch
        return orch

    def get(self, run_id: str) -> Optional[Orchestrator]:
        return self._active.get(run_id)

    def report_for(self, run_id: str) -> Optional[Dict[str, Any]]:
        orch = self._active.get(run_id)
        if orch is not None:
            return orch.report()
        if self.backend is not None:
            return self.backend.load_report(run_id)
        rp = settings.runs_root / run_id / "report.json"
        if rp.exists():
            return json.loads(rp.read_text(encoding="utf-8"))
        return None

    def approve(self, run_id: str, node: str, decision: str, by: str, note: str) -> Orchestrator:
        orch = self._active.get(run_id)
        if orch is None and self.backend is not None:
            # Stateless resume: rebuild the paused run from durable storage.
            orch = Orchestrator.rehydrate(run_id, settings=settings, backend=self.backend)
            if orch is not None:
                self._active[run_id] = orch
        if orch is None:
            raise KeyError(run_id)
        orch.submit_approval(node, decision, by=by, note=note)
        orch.resume()
        return orch

    def list_reports(self) -> List[Dict[str, Any]]:
        if self.backend is not None:
            summaries = {r["run_id"]: r for r in self.backend.list_summaries()}
            for orch in self._active.values():  # freshest wins
                summaries[orch.run_id] = _summarize(orch.report())
            return sorted(summaries.values(), key=lambda r: r.get("run_id", ""))
        reports: Dict[str, Dict[str, Any]] = {}
        if settings.runs_root.exists():
            for rp in sorted(settings.runs_root.glob("*/report.json")):
                try:
                    data = json.loads(rp.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                reports[data["run_id"]] = _summarize(data)
        for orch in self._active.values():
            reports[orch.run_id] = _summarize(orch.report())
        return sorted(reports.values(), key=lambda r: r.get("run_id", ""))


def _summarize(report: Dict[str, Any]) -> Dict[str, Any]:
    m = report.get("metrics", {})
    return {
        "run_id": report["run_id"],
        "scenario": report["scenario"],
        "status": report["status"],
        "success_rate": m.get("success_rate", 0),
        "nodes": m.get("total_nodes", 0),
        "succeeded": m.get("succeeded", 0),
    }


manager = RunManager()
app = FastAPI(title="ASES — Agentic Software Engineering System", version="0.1.0")

# CORS: allow the dashboard (same-origin by default; override for a split SPA).
_origins = os.getenv("ASES_CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in _origins],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# Optional API-key auth on mutating endpoints. Set ASES_API_KEY to enable.
_API_KEY = os.getenv("ASES_API_KEY", "")


def require_api_key(x_api_key: str = Header(default="")) -> None:
    if _API_KEY and x_api_key != _API_KEY:
        raise HTTPException(status_code=401, detail="invalid or missing x-api-key")


class StartRunRequest(BaseModel):
    scenario: str = "greenfield"
    auto_approve: bool = True


class ApprovalRequest(BaseModel):
    decision: str  # "approved" | "rejected"
    by: str = "human"
    note: str = ""


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "version": app.version,
        "persistence": settings.persistence,
        "auth": bool(_API_KEY),
        "llm": settings.llm_enabled,
    }


@app.get("/api/scenarios")
def scenarios() -> Dict[str, Any]:
    return {name: fn() for name, fn in SCENARIOS.items()}


@app.get("/api/dag")
def default_dag() -> Dict[str, Any]:
    return build_sdlc_dag().to_dict()


@app.post("/api/runs", dependencies=[Depends(require_api_key)])
def start_run(req: StartRunRequest) -> Dict[str, Any]:
    if req.scenario not in SCENARIOS:
        raise HTTPException(status_code=404, detail=f"unknown scenario '{req.scenario}'")
    orch = manager.start(req.scenario, auto_approve=req.auto_approve)
    return orch.report()


@app.get("/api/runs")
def list_runs() -> List[Dict[str, Any]]:
    return manager.list_reports()


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> Dict[str, Any]:
    report = manager.report_for(run_id)
    if report is None:
        raise HTTPException(status_code=404, detail="run not found")
    return report


@app.get("/api/runs/{run_id}/audit")
def get_audit(run_id: str) -> Dict[str, Any]:
    report = manager.report_for(run_id)
    if report is None:
        raise HTTPException(status_code=404, detail="run not found")
    return {"run_id": run_id, "events": report.get("audit_events", [])}


@app.post("/api/runs/{run_id}/approvals/{node_id}", dependencies=[Depends(require_api_key)])
def submit_approval(run_id: str, node_id: str, req: ApprovalRequest) -> Dict[str, Any]:
    try:
        orch = manager.approve(run_id, node_id, req.decision, req.by, req.note)
    except KeyError:
        raise HTTPException(status_code=404, detail="active run not found (restart resets state)")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return orch.report()


@app.get("/")
def dashboard() -> Any:
    if _DASHBOARD.exists():
        return FileResponse(_DASHBOARD)
    return JSONResponse({"message": "dashboard.html not found; API is at /api/*"})
