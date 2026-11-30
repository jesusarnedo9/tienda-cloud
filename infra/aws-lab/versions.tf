terraform {
  required_version = "~> 1.17.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.74.0"
    }
  }
  backend "local" {
    path = "../../output/aws/terraform.tfstate"
  }
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.expected_account_id]
  default_tags {
    tags = {
      Project     = "tienda-cloud"
      Environment = "lab"
      ManagedBy   = "Terraform"
    }
  }
}
