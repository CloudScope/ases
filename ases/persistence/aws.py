"""AWS persistence backend: DynamoDB (run state) + S3 (report & artifacts).

Design notes:
- Nested run state / approvals / memory are stored as JSON strings, sidestepping
  DynamoDB's float→Decimal friction and keeping a single, versionable blob.
- The full report (which embeds the audit trail) goes to S3, not DynamoDB, to
  stay well under the 400 KB item limit.
- Generated artifacts are uploaded to ``s3://<bucket>/runs/<id>/workspace/…``.
- ``boto3`` is imported lazily so the platform's core has zero AWS dependency.
- ``list_summaries`` uses a Scan for simplicity; at scale add a GSI on
  ``updated_at`` and Query instead (noted in the Terraform/README).
"""
from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional


class AwsBackend:
    def __init__(self, table: str, bucket: str, region: str = "us-east-1", ttl_days: int = 30) -> None:
        if not bucket:
            raise ValueError("AwsBackend requires an S3 bucket (set ASES_S3_BUCKET)")
        self.table_name = table
        self.bucket = bucket
        self.region = region
        self.ttl_days = ttl_days
        self._ddb_table = None
        self._s3 = None

    # -- lazy AWS clients -----------------------------------------------------
    def _boto3(self):
        try:
            import boto3  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "boto3 is required for the AWS backend. It is preinstalled in the "
                "Lambda runtime; for local use `pip install boto3`."
            ) from exc
        return boto3

    @property
    def table(self):
        if self._ddb_table is None:
            self._ddb_table = self._boto3().resource("dynamodb", region_name=self.region).Table(
                self.table_name
            )
        return self._ddb_table

    @property
    def s3(self):
        if self._s3 is None:
            self._s3 = self._boto3().client("s3", region_name=self.region)
        return self._s3

    # -- write path -----------------------------------------------------------
    def checkpoint(self, orch: Any) -> None:
        state = orch.state
        payload = {
            "state": state.to_dict(),
            "approvals": orch.approvals,
            "memory": orch.memory.snapshot(),
            "inputs": orch.inputs,
        }
        self.table.put_item(
            Item={
                "run_id": state.run_id,
                "scenario": state.scenario,
                "status": state.status,
                "requirement": state.requirement,
                "updated_at": Decimal(int(state.updated_at * 1000)),
                "ttl": int(time.time()) + self.ttl_days * 86400,
                "payload": json.dumps(payload, default=str),
            }
        )

    def finalize(self, orch: Any, report: Dict[str, Any]) -> None:
        self.checkpoint(orch)
        # Full report (incl. audit trail) -> S3.
        self.s3.put_object(
            Bucket=self.bucket,
            Key=f"runs/{orch.run_id}/report.json",
            Body=json.dumps(report, default=str).encode("utf-8"),
            ContentType="application/json",
        )
        # Compact summary -> DynamoDB (for cheap listing).
        m = report.get("metrics", {})
        self.table.update_item(
            Key={"run_id": orch.run_id},
            UpdateExpression="SET summary = :s, #st = :status",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":s": json.dumps({
                    "success_rate": m.get("success_rate", 0),
                    "nodes": m.get("total_nodes", 0),
                    "succeeded": m.get("succeeded", 0),
                    "replans": m.get("replans", 0),
                    "compensations": m.get("compensations", 0),
                }),
                ":status": report.get("status", orch.state.status),
            },
        )
        self._upload_workspace(orch.run_id, orch.workspace)

    def _upload_workspace(self, run_id: str, workspace: Path) -> None:
        if not workspace.exists():
            return
        for file in sorted(workspace.rglob("*")):
            if file.is_dir():
                continue
            rel = file.relative_to(workspace).as_posix()
            self.s3.put_object(
                Bucket=self.bucket,
                Key=f"runs/{run_id}/workspace/{rel}",
                Body=file.read_bytes(),
                ContentType=_content_type(file.suffix),
            )

    # -- read path ------------------------------------------------------------
    def list_summaries(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        kwargs: Dict[str, Any] = {
            "ProjectionExpression": "run_id, scenario, #st, summary, updated_at",
            "ExpressionAttributeNames": {"#st": "status"},
        }
        while True:
            resp = self.table.scan(**kwargs)
            for it in resp.get("Items", []):
                summary = json.loads(it.get("summary", "{}") or "{}")
                rows.append({
                    "run_id": it["run_id"],
                    "scenario": it.get("scenario", ""),
                    "status": it.get("status", ""),
                    "success_rate": summary.get("success_rate", 0),
                    "nodes": summary.get("nodes", 0),
                    "succeeded": summary.get("succeeded", 0),
                })
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return sorted(rows, key=lambda r: r["run_id"])

    def load_report(self, run_id: str) -> Optional[Dict[str, Any]]:
        try:
            obj = self.s3.get_object(Bucket=self.bucket, Key=f"runs/{run_id}/report.json")
            return json.loads(obj["Body"].read())
        except Exception:
            return None

    # -- resume path ----------------------------------------------------------
    def load(self, run_id: str) -> Optional[Dict[str, Any]]:
        resp = self.table.get_item(Key={"run_id": run_id})
        item = resp.get("Item")
        if not item:
            return None
        payload = json.loads(item.get("payload", "{}") or "{}")
        return {
            "scenario": item.get("scenario", ""),
            "requirement": item.get("requirement", ""),
            "state": payload.get("state", {}),
            "approvals": payload.get("approvals", {}),
            "memory": payload.get("memory", {}),
            "inputs": payload.get("inputs", {}),
        }

    def download_workspace(self, run_id: str, dest: Path) -> None:
        prefix = f"runs/{run_id}/workspace/"
        try:
            paginator = self.s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    rel = key[len(prefix):]
                    target = dest / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    body = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
                    target.write_bytes(body)
        except Exception:
            return


def _content_type(suffix: str) -> str:
    return {
        ".json": "application/json",
        ".md": "text/markdown",
        ".py": "text/x-python",
        ".txt": "text/plain",
        ".html": "text/html",
    }.get(suffix, "application/octet-stream")
