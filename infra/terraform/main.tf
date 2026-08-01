provider "aws" {
  region = var.aws_region
}

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  name = "${var.project}-${var.environment}"

  common_tags = merge(
    {
      Project     = var.project
      Environment = var.environment
      ManagedBy   = "terraform"
      Application = "ases-agentic-sdlc"
    },
    var.tags,
  )

  # Build artifacts produced by scripts/build_lambda.sh (run before apply).
  lambda_build_dir = "${path.module}/../../build/lambda"
}
