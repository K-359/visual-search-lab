terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }

  # バケット名は backend.hcl で渡す（backend.hcl.example を参照）。
  # ロックは S3 のロックファイルで行う（DynamoDB は使わない）
  backend "s3" {
    key          = "main/terraform.tfstate"
    region       = "ap-northeast-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "ap-northeast-1"
  # このプロジェクトで作るものには、すべてタグを付ける（ADR 0016）
  default_tags {
    tags = {
      project = "visual-search-lab"
    }
  }
}

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  name       = "vsl"
  account_id = data.aws_caller_identity.current.account_id
}
