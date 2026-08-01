"""Persistence backend protocol.

A backend is called by the orchestrator at two points — ``checkpoint`` on every
state save and ``finalize`` when the run ends (report + artifacts) — and by the
API for reads (``list_summaries`` / ``load_report``) and for resuming a paused
run across stateless invocations (``load`` + ``download_workspace``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable


@runtime_checkable
class PersistenceBackend(Protocol):
    # -- write path (called by the engine) -----------------------------------
    def checkpoint(self, orch: Any) -> None:
        """Persist run state + approvals + memory (idempotent, per _save)."""
        ...

    def finalize(self, orch: Any, report: Dict[str, Any]) -> None:
        """Persist the final report and upload generated artifacts."""
        ...

    # -- read path (called by the API / dashboard) ---------------------------
    def list_summaries(self) -> List[Dict[str, Any]]:
        """Return compact run summaries for the runs list."""
        ...

    def load_report(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Return the full persisted report for a run, or None."""
        ...

    # -- resume path (rehydrate a paused run) --------------------------------
    def load(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Return {state, approvals, memory, scenario, requirement, inputs}."""
        ...

    def download_workspace(self, run_id: str, dest: Path) -> None:
        """Restore generated artifacts to ``dest`` (best-effort)."""
        ...
