# StepSolve on AWS: one EC2 instance running Docker Compose behind CloudFront.
#
#   browser ──HTTPS──> CloudFront ─┬─ /*      ─> S3 (the built web app, private, via OAC)
#                                  └─ /api/*  ─> EC2 :80 (FastAPI), CloudFront only
#
# State lives in S3 (see infra/bootstrap); `terraform init -backend-config=backend.hcl`.
# Images are built by GitHub Actions, pushed to ECR, and started on the instance through
# SSM Run Command, so the instance needs no SSH and no inbound port but 80 from CloudFront.

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  backend "s3" {}
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "stepsolve" }
  }
}

# CloudFront certificates must live in us-east-1.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"
  default_tags {
    tags = { Project = "stepsolve" }
  }
}

data "aws_caller_identity" "me" {}

locals {
  name       = "stepsolve"
  account_id = data.aws_caller_identity.me.account_id
  use_domain = var.domain_name != ""
}
