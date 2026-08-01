"""ASES — Agentic Software Engineering System.

A production-style multi-agent platform that transforms a requirement into a
reviewable engineering outcome through a governed SDLC orchestration layer.

Public surface:
    from ases import run_pipeline, build_sdlc_dag
"""
from __future__ import annotations

from ases.config import Settings, settings
from ases.workflows.sdlc import build_sdlc_dag
from ases.orchestrator.engine import Orchestrator, run_pipeline

__all__ = [
    "Settings",
    "settings",
    "build_sdlc_dag",
    "Orchestrator",
    "run_pipeline",
]

__version__ = "0.1.0"
