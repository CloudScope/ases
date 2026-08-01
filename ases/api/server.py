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
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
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
    """Registry of orchestrators for the server process lifetime."""

    def __init__(self) -> None:
        self._active: Dict[str, Orchestrator] = {}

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

    def approve(self, run_id: str, node: str, decision: str, by: str, note: str) -> Orchestrator:
        orch = self._active.get(run_id)
        if orch is None:
            raise KeyError(run_id)
        orch.submit_approval(node, decision, by=by, note=note)
        orch.resume()
        return orch

    def list_reports(self) -> List[Dict[str, Any]]:
        reports: Dict[str, Dict[str, Any]] = {}
        # Persisted runs on disk (survive restarts).
        if settings.runs_root.exists():
            for rp in sorted(settings.runs_root.glob("*/report.json")):
                try:
                    data = json.loads(rp.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                reports[data["run_id"]] = _summarize(data)
        # Active runs (fresh state may be ahead of disk).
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


class StartRunRequest(BaseModel):
    scenario: str = "greenfield"
    auto_approve: bool = True


class ApprovalRequest(BaseModel):
    decision: str  # "approved" | "rejected"
    by: str = "human"
    note: str = ""


@app.get("/api/scenarios")
def scenarios() -> Dict[str, Any]:
    return {name: fn() for name, fn in SCENARIOS.items()}


@app.get("/api/dag")
def default_dag() -> Dict[str, Any]:
    return build_sdlc_dag().to_dict()


@app.post("/api/runs")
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
    orch = manager.get(run_id)
    if orch is not None:
        return orch.report()
    rp = settings.runs_root / run_id / "report.json"
    if rp.exists():
        return json.loads(rp.read_text(encoding="utf-8"))
    raise HTTPException(status_code=404, detail="run not found")


@app.get("/api/runs/{run_id}/audit")
def get_audit(run_id: str) -> Dict[str, Any]:
    orch = manager.get(run_id)
    if orch is not None:
        return {"run_id": run_id, "events": orch.audit.to_list()}
    ap = settings.runs_root / run_id / "audit.jsonl"
    if ap.exists():
        events = [json.loads(line) for line in ap.read_text(encoding="utf-8").splitlines() if line]
        return {"run_id": run_id, "events": events}
    raise HTTPException(status_code=404, detail="run not found")


@app.post("/api/runs/{run_id}/approvals/{node_id}")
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
