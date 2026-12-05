# 写真用バケット（原本・サムネイル・プレビュー）と、モデル用バケット。
# どちらもパブリックアクセスを完全にブロックし、TLS 以外を拒否する（security.md 5章）。

# --- 写真用 -------------------------------------------------------------------

resource "aws_s3_bucket" "photos" {
  bucket = "${local.name}-photos-${local.account_id}"

  # 写真が入ったバケットを、terraform destroy などで誤って消さない
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "photos" {
  bucket                  = aws_s3_bucket.photos.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "photos" {
  bucket = aws_s3_bucket.photos.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "photos" {
  bucket = aws_s3_bucket.photos.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# 削除は削除マーカーを置くだけにし、古いバージョンはライフサイクルで消す（ADR 0013）。
# ノードが侵害されても、期間内なら写真を復元できる
resource "aws_s3_bucket_versioning" "photos" {
  bucket = aws_s3_bucket.photos.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "photos" {
  bucket = aws_s3_bucket.photos.id

  rule {
    id     = "expire-noncurrent-versions"
    status = "Enabled"
    filter {}
    # バックアップの保持期間と揃える（security.md 5章）
    noncurrent_version_expiration {
      noncurrent_days = var.photo_noncurrent_days
    }
    # 古いバージョンが消えた後に残る削除マーカーを片付ける
    expiration {
      expired_object_delete_marker = true
    }
  }

  # PostgreSQL のバックアップは、作ってから30日で消す（ADR 0018）
  rule {
    id     = "expire-postgres-backups"
    status = "Enabled"
    filter {
      prefix = "backups/postgres/"
    }
    expiration {
      days = var.photo_noncurrent_days
    }
  }

  rule {
    id     = "abort-incomplete-multipart-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.photos]
}

# オブジェクトの読み書き・削除は、VPC のゲートウェイエンドポイント経由だけを許可する（ADR 0011、security.md 6章）。
# s3:* ではなくオブジェクト操作だけを対象にし、Terraform からのバケット設定の管理は残す。
# 管理者でも、Mac やコンソールからはオブジェクトを読めなくなる
resource "aws_s3_bucket_policy" "photos" {
  bucket = aws_s3_bucket.photos.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.photos.arn, "${aws_s3_bucket.photos.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "DenyObjectAccessOutsideVpce"
        Effect    = "Deny"
        Principal = "*"
        Action = [
          "s3:GetObject",
          "s3:GetObjectVersion",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:DeleteObjectVersion",
        ]
        Resource  = "${aws_s3_bucket.photos.arn}/*"
        Condition = { StringNotEquals = { "aws:SourceVpce" = aws_vpc_endpoint.s3.id } }
      },
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.photos]
}

# --- モデル用 -----------------------------------------------------------------
# モデルの重みを置く。写真は含まないので VPC 限定にはせず、Mac から置けるようにする（infrastructure.md 3章）

resource "aws_s3_bucket" "models" {
  bucket = "${local.name}-models-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "models" {
  bucket                  = aws_s3_bucket.models.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "models" {
  bucket = aws_s3_bucket.models.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "models" {
  bucket = aws_s3_bucket.models.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "models" {
  bucket = aws_s3_bucket.models.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.models.arn, "${aws_s3_bucket.models.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.models]
}
