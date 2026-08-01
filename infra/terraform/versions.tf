terraform {
  # S3 native state locking (use_lockfile) requires Terraform >= 1.11.
  required_version = ">= 1.11.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.40"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }

  # Remote state in S3 with S3-native locking (a `.tflock` object alongside the
  # state — no DynamoDB lock table needed). The bucket must already exist.
  backend "s3" {
    bucket       = "terraform-backend-bucket-085960855786"
    key          = "ases/terraform.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }
}
