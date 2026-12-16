terraform {
  required_version = ">= 1.10"

  # Local state for now. To share it, create a bucket (as in hackaton-pey/infra/terraform/bootstrap),
  # switch to `backend "s3" {}` and run: terraform init -backend-config=backend.hcl -migrate-state
  backend "local" {}

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.7"
    }
    # Only used when domain_name is set. Reads CLOUDFLARE_API_TOKEN from the environment.
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region  = var.aws_region
  profile = var.aws_profile
  default_tags {
    tags = {
      Project   = var.project
      Stage     = var.stage
      ManagedBy = "terraform"
    }
  }
}

provider "cloudflare" {}
