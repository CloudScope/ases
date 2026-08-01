output "api_endpoint" {
  description = "Base URL of the deployed ASES dashboard + API."
  value       = aws_apigatewayv2_stage.default.invoke_url
}

output "lambda_function_name" {
  description = "Name of the API Lambda function."
  value       = aws_lambda_function.api.function_name
}

output "dynamodb_table" {
  description = "Run-state DynamoDB table name."
  value       = aws_dynamodb_table.runs.name
}

output "artifacts_bucket" {
  description = "S3 bucket holding reports and generated artifacts."
  value       = aws_s3_bucket.artifacts.bucket
}

output "lambda_log_group" {
  description = "CloudWatch log group for the Lambda."
  value       = aws_cloudwatch_log_group.lambda.name
}

output "region" {
  description = "AWS region."
  value       = var.aws_region
}
