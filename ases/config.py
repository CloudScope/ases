"""Central configuration for the ASES platform.

Everything is environment-overridable so the platform behaves the same from the
CLI, the API server, and the test suite.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    """Runtime settings.

    The platform is deterministic and fully runnable with zero configuration.
    Setting ``ASES_LLM=on`` (and providing Anthropic credentials) upgrades the
    agents' reasoning to Claude while keeping the orchestration identical.
    """

    # Where pipeline artifacts (generated code, docs, tests) are written.
    # On Lambda the only writable path is /tmp, so these are env-overridable.
    workspace_root: Path = field(
        default_factory=lambda: Path(os.getenv("ASES_WORKSPACE_ROOT", str(REPO_ROOT / "workspace")))
    )
    # Where run state, audit logs, and memory snapshots are persisted.
    runs_root: Path = field(
        default_factory=lambda: Path(os.getenv("ASES_RUNS_ROOT", str(REPO_ROOT / "runs")))
    )

    # LLM augmentation. Off by default -> deterministic agents, no network, no key.
    llm_enabled: bool = field(default_factory=lambda: _env_bool("ASES_LLM", False))
    llm_model: str = field(default_factory=lambda: os.getenv("ASES_LLM_MODEL", "claude-opus-4-8"))
    llm_max_tokens: int = field(default_factory=lambda: _env_int("ASES_LLM_MAX_TOKENS", 4096))

    # Governance / autonomy boundaries.
    default_max_retries: int = field(default_factory=lambda: _env_int("ASES_MAX_RETRIES", 2))
    retry_base_delay_s: float = 0.0  # kept 0 for fast, deterministic demos
    max_replans: int = field(default_factory=lambda: _env_int("ASES_MAX_REPLANS", 3))
    # Parallel execution of an independent ready-wave (fan-out). 1 = sequential.
    max_workers: int = field(default_factory=lambda: _env_int("ASES_MAX_WORKERS", 4))
    # When True, human-approval checkpoints are auto-approved (unattended runs,
    # tests, demos). The checkpoint is still recorded in the audit trail.
    auto_approve: bool = field(default_factory=lambda: _env_bool("ASES_AUTO_APPROVE", True))

    # Durable persistence backend: "local" (files) or "aws" (DynamoDB + S3).
    persistence: str = field(default_factory=lambda: os.getenv("ASES_PERSISTENCE", "local"))
    dynamodb_table: str = field(default_factory=lambda: os.getenv("ASES_DDB_TABLE", "ases-runs"))
    s3_bucket: str = field(default_factory=lambda: os.getenv("ASES_S3_BUCKET", ""))
    aws_region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "ap-south-1"))
    artifact_ttl_days: int = field(default_factory=lambda: _env_int("ASES_ARTIFACT_TTL_DAYS", 30))

    def ensure_dirs(self) -> None:
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.runs_root.mkdir(parents=True, exist_ok=True)


settings = Settings()
