# ASES — AWS Serverless Deployment

Production deployment of ASES as a **serverless** application on AWS:

```
Client ─▶ API Gateway (HTTP API, throttled, CORS)
            └▶ AWS Lambda (arm64, Mangum + FastAPI)   ← runs the whole SDLC DAG
                 ├─ DynamoDB  (run state, approvals, memory — PITR, TTL, SSE)
                 └─ S3        (report.json + generated artifacts — versioned, SSE, TLS-only)
            X-Ray tracing · CloudWatch logs (Lambda + API access logs)
            Bedrock (Amazon Nova Pro, via Converse) — optional LLM augmentation
```

Everything is defined in **Terraform** under `infra/terraform/`. The whole
10+1-node pipeline runs inside a single Lambda invocation (it's deterministic and
completes in milliseconds), so there is no Step Functions layer to manage; durable
state lives in DynamoDB + S3 so nothing depends on Lambda's ephemeral filesystem.

## CI/CD via GitHub Actions (recommended)

Two workflows ship in `.github/workflows/`:

- **`ci.yml`** — on every PR/push: runs the platform tests, builds the Lambda
  package, and `terraform fmt -check` + `validate`. No AWS access needed.
- **`deploy.yml`** — on push to `main` (or manual `workflow_dispatch`): tests →
  build → `terraform apply`, deploying to **ap-south-1**. Authentication uses
  **OIDC to assume your existing IAM role** — no long-lived AWS keys in GitHub.

### One-time setup in the GitHub repo

| Kind | Name | Required | Purpose |
|---|---|---|---|
| Secret | `AWS_DEPLOY_ROLE_ARN` | ✅ | ARN of your **existing** IAM role that GitHub Actions assumes (its trust policy must allow this repo's OIDC subject). |
| Secret | `ASES_API_KEY` | optional | If set, enables `x-api-key` auth on the API. |

**Terraform state is remote by default** — configured in `versions.tf` to use S3
with **native state locking** (a `.tflock` object, no DynamoDB lock table):

```hcl
backend "s3" {
  bucket       = "terraform-backend-bucket-085960855786"
  key          = "ases/terraform.tfstate"
  region       = "ap-south-1"
  encrypt      = true
  use_lockfile = true          # requires Terraform >= 1.11
}
```

The bucket must already exist, and the deploy role needs `s3:GetObject`,
`s3:PutObject`, `s3:DeleteObject`, and `s3:ListBucket` on it (plus the lock
object). No repo variables are needed for state.

The existing role's **trust policy** must permit the GitHub OIDC provider for
this repository, e.g.:

```json
{
  "Effect": "Allow",
  "Principal": { "Federated": "arn:aws:iam::<account-id>:oidc-provider/token.actions.githubusercontent.com" },
  "Action": "sts:AssumeRoleWithWebIdentity",
  "Condition": {
    "StringEquals": { "token.actions.githubusercontent.com:aud": "sts.amazonaws.com" },
    "StringLike":   { "token.actions.githubusercontent.com:sub": "repo:<org>/<repo>:*" }
  }
}
```

The role also needs permissions to manage the stack's resources (Lambda, API
Gateway, DynamoDB, S3, IAM role for the function, CloudWatch Logs) and to
read/write the Terraform state bucket/lock table.

Terraform is pinned to **1.11.4** in the workflows (S3 native locking needs
≥ 1.11). Action versions are pinned to current majors: `actions/checkout@v4`,
`actions/setup-python@v5`, `hashicorp/setup-terraform@v3`,
`aws-actions/configure-aws-credentials@v4`.

## Manual deploy (local) — Prerequisites

- AWS account + credentials configured (`aws configure` / SSO / env vars).
- Terraform ≥ 1.5, Python 3.12 with `pip`.
- (Optional) Amazon Bedrock model access enabled if you turn LLM mode on.

## Deploy

```bash
# 1. Configure (optional — all values have defaults)
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
$EDITOR infra/terraform/terraform.tfvars        # region, api_key, throttling, ...

# 2. Build the Lambda package (app + deps into build/lambda)
make build-lambda

# 3. Provision
cd infra/terraform
terraform init
terraform apply                                 # review plan, type 'yes'

# ...or one-liner from repo root:
make deploy
```

Terraform prints the endpoint:

```
Outputs:
api_endpoint     = "https://abc123.execute-api.ap-south-1.amazonaws.com"
artifacts_bucket = "ases-dev-artifacts-123456789012"
dynamodb_table   = "ases-dev-runs"
```

Open `api_endpoint` in a browser for the dashboard. Smoke-test:

```bash
API=$(cd infra/terraform && terraform output -raw api_endpoint)
curl -s $API/api/health | jq .
curl -s -XPOST $API/api/runs -H 'content-type: application/json' \
     -d '{"scenario":"brownfield","auto_approve":true}' | jq '{run_id,status,metrics}'
```

## Configuration (Terraform variables)

| Variable | Default | Purpose |
|---|---|---|
| `aws_region` | `ap-south-1` | Region |
| `project` / `environment` | `ases` / `dev` | Resource name prefix (`ases-dev-…`) |
| `lambda_memory_mb` / `lambda_timeout_s` | `512` / `30` | Lambda sizing |
| `api_key` | `""` | If set, `x-api-key` is required on `POST` endpoints |
| `cors_origins` | `*` | Lock to your dashboard origin in prod |
| `api_throttle_burst` / `api_throttle_rate` | `50` / `20` | API Gateway throttling |
| `log_retention_days` | `30` | CloudWatch retention |
| `artifact_ttl_days` | `30` | DynamoDB TTL + S3 lifecycle expiry |
| `enable_xray` | `true` | Active tracing |
| `enable_bedrock` / `enable_llm` | `false` | Grant Bedrock invoke + turn LLM on |
| `bedrock_model_id` | `apac.amazon.nova-pro-v1:0` | Amazon Nova Pro (APAC inference profile) via Converse |
| `lambda_reserved_concurrency` | `-1` | Cap concurrency if desired |

## Production hardening built in

- **Least-privilege IAM** — the Lambda role can touch only *this* run table and
  artifacts bucket, its own log group, and (conditionally) X-Ray / Bedrock.
- **Encryption everywhere** — S3 SSE + TLS-only bucket policy; DynamoDB SSE + PITR.
- **Lifecycle & TTL** — old runs expire automatically (DynamoDB TTL, S3 lifecycle).
- **Deletion protection** on the prod DynamoDB table; non-prod buckets `force_destroy`.
- **Throttling + access logs** on the API stage; structured JSON access logs.
- **Optional API-key auth** and configurable CORS.
- **Observability** — X-Ray traces + CloudWatch logs; every governance action is
  also in the app's own audit trail (persisted to S3 in the report).

## Human-in-the-loop on serverless

Auto-approved runs finish in one invocation. For manual approvals, the run pauses
and its full state is persisted to DynamoDB (+ artifacts to S3). A later approval
call lands on a *different* Lambda instance, which **rehydrates** the run from
DynamoDB/S3 (`Orchestrator.rehydrate`), applies the decision, and resumes — so the
HITL flow works across stateless invocations.

## Remote state

Configured in `versions.tf`: S3 bucket `terraform-backend-bucket-085960855786`
(key `ases/terraform.tfstate`, region `ap-south-1`) with **S3 native locking**
(`use_lockfile = true`, Terraform ≥ 1.11) — no DynamoDB lock table required.
The bucket must exist and the deploy role must have read/write on it.

## Scaling notes

- `list_runs` uses a DynamoDB **Scan** for simplicity. At scale, add a GSI on an
  `updated_at` attribute and switch `AwsBackend.list_summaries` to a **Query**.
- Lambda concurrency scales automatically; set `lambda_reserved_concurrency` to
  bound cost/blast-radius.

## Teardown

```bash
make tf-destroy      # or: cd infra/terraform && terraform destroy
```

(Non-prod buckets are `force_destroy`; a prod bucket must be emptied first.)
