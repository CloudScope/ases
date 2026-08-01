variable "aws_region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "ap-south-1"
}

variable "project" {
  description = "Project/name prefix for all resources."
  type        = string
  default     = "ases"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.project))
    error_message = "project must be 2-21 chars, lowercase alphanumeric or hyphen, starting with a letter."
  }
}

variable "environment" {
  description = "Deployment environment (dev|staging|prod)."
  type        = string
  default     = "dev"
  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of dev, staging, prod."
  }
}

variable "lambda_memory_mb" {
  description = "Lambda memory (MB). More memory also raises CPU share."
  type        = number
  default     = 512
}

variable "lambda_timeout_s" {
  description = "Lambda timeout (seconds). The pipeline is fast; allow headroom for cold start + LLM."
  type        = number
  default     = 30
}

variable "log_retention_days" {
  description = "CloudWatch log retention for Lambda and API access logs."
  type        = number
  default     = 30
}

variable "api_throttle_burst" {
  description = "API Gateway stage throttling burst limit."
  type        = number
  default     = 50
}

variable "api_throttle_rate" {
  description = "API Gateway stage throttling steady-state rate (req/s)."
  type        = number
  default     = 20
}

variable "cors_origins" {
  description = "Allowed CORS origins for the API (comma-separated, or * for any)."
  type        = string
  default     = "*"
}

variable "api_key" {
  description = "Optional API key required on mutating endpoints (x-api-key). Empty disables auth."
  type        = string
  default     = ""
  sensitive   = true
}

variable "artifact_ttl_days" {
  description = "Days to retain run records (DynamoDB TTL) and artifacts (S3 lifecycle)."
  type        = number
  default     = 30
}

variable "enable_xray" {
  description = "Enable AWS X-Ray active tracing on the Lambda."
  type        = bool
  default     = true
}

variable "enable_bedrock" {
  description = "Grant the Lambda permission to invoke Amazon Bedrock (Claude) for LLM-mode."
  type        = bool
  default     = false
}

variable "enable_llm" {
  description = "Turn on LLM augmentation in the deployed app (requires enable_bedrock)."
  type        = bool
  default     = false
}

variable "bedrock_model_id" {
  description = "Bedrock model id (via the Converse API). Defaults to the Amazon Nova Pro APAC cross-region inference profile for ap-south-1."
  type        = string
  default     = "apac.amazon.nova-pro-v1:0"
}

variable "lambda_reserved_concurrency" {
  description = "Reserved concurrency for the Lambda (-1 = unreserved)."
  type        = number
  default     = -1
}

variable "tags" {
  description = "Extra tags applied to all resources."
  type        = map(string)
  default     = {}
}
