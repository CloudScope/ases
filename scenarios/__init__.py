"""Three demonstration scenarios: greenfield, brownfield, ambiguous.

Each returns the inputs the orchestrator needs — a requirement, a scenario type,
and scenario-specific ``inputs`` (e.g. an existing-codebase map for brownfield).
The workflow DAG itself is scenario-agnostic; behavior differences emerge from
how the agents reason over these inputs.
"""
from __future__ import annotations

from typing import Any, Callable, Dict


def greenfield() -> Dict[str, Any]:
    return {
        "scenario": "greenfield",
        "requirement": (
            "Build a URL shortener service from scratch with core APIs "
            "(shorten, redirect), click analytics, and reliability features."
        ),
        "inputs": {},
    }


def brownfield() -> Dict[str, Any]:
    return {
        "scenario": "brownfield",
        "requirement": (
            "Add per-code click analytics and per-client rate limiting to the "
            "existing URL shortener, without breaking the public API, and harden "
            "the service for production."
        ),
        "inputs": {
            # A map of the "existing" codebase for impact analysis.
            "existing_modules": [
                {"name": "api", "path": "url_shortener/app.py"},
                {"name": "store", "path": "url_shortener/store.py"},
                {"name": "models", "path": "url_shortener/models.py"},
            ],
            # Triggers the security agent's hardening re-plan (adds headers).
            "require_hardening": True,
        },
    }


def ambiguous() -> Dict[str, Any]:
    return {
        "scenario": "ambiguous",
        "requirement": (
            "Make the URL shortener better and ready for scale. It should be fast "
            "and secure."
        ),
        "inputs": {},
    }


SCENARIOS: Dict[str, Callable[[], Dict[str, Any]]] = {
    "greenfield": greenfield,
    "brownfield": brownfield,
    "ambiguous": ambiguous,
}


def get_scenario(name: str) -> Dict[str, Any]:
    if name not in SCENARIOS:
        raise KeyError(f"unknown scenario '{name}'. Choose from {list(SCENARIOS)}")
    return SCENARIOS[name]()
