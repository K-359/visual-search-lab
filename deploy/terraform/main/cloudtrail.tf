# CloudTrail の証跡（security.md 投入前チェックリスト）。管理イベント（誰がいつ何を変えたか）を S3 に残す。
# イベント履歴（90日）は証跡がなくても見られるが、それより長く残し、改ざんを検出できるようにする。
#
# - アカウントで最初の証跡なので、管理イベントの記録は無料。費用は S3 の保存料だけ [要確認]
# - 証跡はアカウント全体の記録になる（同じアカウントの nebou-ogori の操作も含む）。全リージョン分を記録する
# - データイベント（S3 のオブジェクトの読み書き）は記録しない。件数に応じて課金されるため

resource "aws_s3_bucket" "cloudtrail" {
  bucket = "${local.name}-cloudtrail-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "cloudtrail" {
  bucket                  = aws_s3_bucket.cloudtrail.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "cloudtrail" {
  bucket = aws_s3_bucket.cloudtrail.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "cloudtrail" {
  bucket = aws_s3_bucket.cloudtrail.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "cloudtrail" {
  bucket = aws_s3_bucket.cloudtrail.id
  rule {
    id     = "expire-logs"
    status = "Enabled"
    filter {}
    expiration {
      days = var.cloudtrail_retention_days
    }
  }
}

locals {
  trail_name = "${local.name}-account"
  trail_arn  = "arn:aws:cloudtrail:${data.aws_region.current.region}:${local.account_id}:trail/${local.trail_name}"
}

# CloudTrail がこのバケットに書けるようにする。この証跡からの書き込みだけに限る
resource "aws_s3_bucket_policy" "cloudtrail" {
  bucket = aws_s3_bucket.cloudtrail.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.cloudtrail.arn, "${aws_s3_bucket.cloudtrail.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "CloudTrailAclCheck"
        Effect    = "Allow"
        Principal = { Service = "cloudtrail.amazonaws.com" }
        Action    = "s3:GetBucketAcl"
        Resource  = aws_s3_bucket.cloudtrail.arn
        Condition = { StringEquals = { "aws:SourceArn" = local.trail_arn } }
      },
      {
        Sid       = "CloudTrailWrite"
        Effect    = "Allow"
        Principal = { Service = "cloudtrail.amazonaws.com" }
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.cloudtrail.arn}/AWSLogs/${local.account_id}/*"
        Condition = { StringEquals = { "aws:SourceArn" = local.trail_arn } }
      },
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.cloudtrail]
}

resource "aws_cloudtrail" "account" {
  name                          = local.trail_name
  s3_bucket_name                = aws_s3_bucket.cloudtrail.id
  is_multi_region_trail         = true
  include_global_service_events = true # IAM・サインインなど、グローバルなサービスの操作
  enable_log_file_validation    = true # ログが書き換えられていないかを確かめられるようにする

  depends_on = [aws_s3_bucket_policy.cloudtrail]
}

variable "cloudtrail_retention_days" {
  description = "CloudTrail のログを残す日数。事故に気づくまでの時間を考えて1年にする"
  type        = number
  default     = 365
}
