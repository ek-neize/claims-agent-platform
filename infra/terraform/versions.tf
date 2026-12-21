terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
  # Local state for now. Lesson 6 moves state to an S3 backend for CI/CD.
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      project     = "claims-agent-platform"
      environment = var.environment
      managed_by  = "terraform"
    }
  }
}
