"""Durable persistence backends.

The engine writes run state, audit, memory, report, and generated artifacts to
the local filesystem by default (``runs/<id>/``). In a stateless serverless
deployment that filesystem is ephemeral, so a *backend* mirrors those writes to
durable stores:

- ``AwsBackend`` -> run state/audit/memory in DynamoDB, report + artifacts in S3.

Backends are optional and additive: a failure in the backend is audited but
never crashes a run. Selection is driven by ``settings.persistence``.
"""
from __future__ import annotations

from typing import Optional

from ases.config import Settings, settings as default_settings
from ases.persistence.base import PersistenceBackend

__all__ = ["PersistenceBackend", "get_backend"]


def get_backend(settings: Optional[Settings] = None) -> Optional[PersistenceBackend]:
    """Resolve the configured backend, or ``None`` for local-file-only mode."""
    settings = settings or default_settings
    if settings.persistence == "aws":
        from ases.persistence.aws import AwsBackend

        return AwsBackend(
            table=settings.dynamodb_table,
            bucket=settings.s3_bucket,
            region=settings.aws_region,
        )
    return None
