# Package + deploy the FastAPI app as a single Lambda (Mangum adapter).
# Run `scripts/build_lambda.sh` (or `make build-lambda`) before apply so the
# build directory contains the app + its dependencies.

data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = local.lambda_build_dir
  output_path = "${path.module}/../../build/lambda.zip"
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${local.name}-api"
  retention_in_days = var.log_retention_days
  tags              = local.common_tags
}

resource "aws_lambda_function" "api" {
  function_name = "${local.name}-api"
  role          = aws_iam_role.lambda.arn
  handler       = "ases.lambda_handler.handler"
  runtime       = "python3.12"
  architectures = ["arm64"]

  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256

  memory_size = var.lambda_memory_mb
  timeout     = var.lambda_timeout_s

  reserved_concurrent_executions = var.lambda_reserved_concurrency

  tracing_config {
    mode = var.enable_xray ? "Active" : "PassThrough"
  }

  environment {
    variables = {
      ASES_PERSISTENCE       = "aws"
      ASES_DDB_TABLE         = aws_dynamodb_table.runs.name
      ASES_S3_BUCKET         = aws_s3_bucket.artifacts.bucket
      ASES_RUNS_ROOT         = "/tmp/ases"
      ASES_WORKSPACE_ROOT    = "/tmp/ases/workspace"
      ASES_ARTIFACT_TTL_DAYS = tostring(var.artifact_ttl_days)
      ASES_CORS_ORIGINS      = var.cors_origins
      ASES_API_KEY           = var.api_key
      ASES_MAX_WORKERS       = "4"
      ASES_AUTO_APPROVE      = "true"
      ASES_LLM               = var.enable_llm ? "on" : "off"
      ASES_LLM_BACKEND       = "bedrock"
      ASES_BEDROCK_MODEL     = var.bedrock_model_id
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda]
  tags       = local.common_tags
}
