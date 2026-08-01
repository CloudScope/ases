# Terraform — ASES serverless infrastructure

Provisions the AWS serverless stack for ASES. See the repo-root
[`DEPLOYMENT.md`](../../DEPLOYMENT.md) for the full guide.

## Files

| File | Resources |
|---|---|
| `versions.tf` | Terraform + provider versions; optional remote state backend |
| `main.tf` | Provider, tags, locals |
| `s3.tf` | Artifacts bucket (private, SSE, versioned, lifecycle, TLS-only) |
| `dynamodb.tf` | Run-state table (on-demand, PITR, TTL, SSE) |
| `iam.tf` | Least-privilege Lambda execution role |
| `lambda.tf` | Packaged Lambda + log group |
| `apigw.tf` | HTTP API, `$default` route, stage (throttling + access logs) |
| `outputs.tf` | Endpoint URL, bucket, table, function name |
| `variables.tf` | All inputs (see `terraform.tfvars.example`) |

## Quick start

```bash
make build-lambda        # from repo root — REQUIRED before plan/apply
cd infra/terraform
terraform init
terraform apply
```

`make tf-plan` / `make tf-apply` / `make deploy` run the build step automatically.

## Notes

- The Lambda package is built by `scripts/build_lambda.sh` into `../../build/lambda`
  and zipped by the `archive_file` data source. Rebuild after code changes.
- `list_runs` uses a DynamoDB Scan; add a GSI on `updated_at` for large volumes.
