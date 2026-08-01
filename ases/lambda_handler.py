"""AWS Lambda entrypoint.

Wraps the FastAPI app with Mangum so a single Lambda, fronted by an API Gateway
HTTP API, serves the dashboard, runs the pipeline, and handles approvals. The
whole 10+1-node pipeline runs inside one invocation (it is deterministic and
completes in milliseconds); durable state goes to DynamoDB + S3 via the AWS
persistence backend, so nothing depends on the ephemeral Lambda filesystem.

Terraform sets the handler to ``ases.lambda_handler.handler`` and injects:
    ASES_PERSISTENCE=aws, ASES_DDB_TABLE, ASES_S3_BUCKET,
    ASES_RUNS_ROOT=/tmp/ases, ASES_WORKSPACE_ROOT=/tmp/ases/workspace
"""
from __future__ import annotations

import os

# Ensure writable, ephemeral paths on Lambda before settings are constructed.
os.environ.setdefault("ASES_RUNS_ROOT", "/tmp/ases")
os.environ.setdefault("ASES_WORKSPACE_ROOT", "/tmp/ases/workspace")

from mangum import Mangum  # noqa: E402

from ases.api.server import app  # noqa: E402

# `lifespan="off"` — the app has no startup/shutdown hooks to run per invocation.
handler = Mangum(app, lifespan="off")
