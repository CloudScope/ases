# Run-state table. On-demand billing, encrypted, PITR, TTL-expired.

resource "aws_dynamodb_table" "runs" {
  name         = "${local.name}-runs"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "run_id"

  attribute {
    name = "run_id"
    type = "S"
  }

  # `ttl` epoch-seconds attribute set by the app -> automatic expiry of old runs.
  ttl {
    attribute_name = "ttl"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true # AWS-owned KMS key; supply kms_key_arn for a CMK if required
  }

  deletion_protection_enabled = var.environment == "prod"

  tags = local.common_tags

  # NOTE: list_runs uses a Scan for simplicity. At scale, add a GSI on an
  # `updated_at` attribute and switch the backend to Query for cheaper listing.
}
