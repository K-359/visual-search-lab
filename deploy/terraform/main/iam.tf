# CPU機と GPU機の IAM ロール（security.md「コンテナの権限」、ADR 0015）。
#
# - CPU機: api・thumbnailer が使う。写真の読み書きと削除マーカーの作成まで。古いバージョンは消せない
# - GPU機: indexer が使う。原本とモデルの読み取りだけ
# どちらも SSM（Run Command・Session Manager）で接続できるようにし、SSH は使わない。

locals {
  ssm_parameter_arn = "arn:aws:ssm:${data.aws_region.current.region}:${local.account_id}:parameter"
}

# ECR からイメージを pull する権限。push はさせない（イメージを差し替えられないようにする）
data "aws_iam_policy_document" "ecr_pull" {
  for_each = { cpu = ["app", "ml", "web"], gpu = ["ml"] }
  statement {
    sid       = "EcrAuth"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid = "EcrPull"
    actions = [
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
      "ecr:BatchCheckLayerAvailability",
    ]
    resources = [for r in each.value : aws_ecr_repository.this[r].arn]
  }
}

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

# AmazonSSMManagedInstanceCore は ssm:GetParameter(s) をすべてのパラメータに許可している。
# そのままだと、どちらの機械も他方のシークレット（や同じアカウントの他のパラメータ）を読めてしまうので、
# 自分のパス以外のパラメータの読み取りを明示的に拒否する（infrastructure.md 8章）
data "aws_iam_policy_document" "deny_other_parameters" {
  for_each = toset(["cpu", "gpu"])
  statement {
    sid    = "DenyParametersOutsideOwnPath"
    effect = "Deny"
    actions = [
      "ssm:GetParameter",
      "ssm:GetParameters",
      "ssm:GetParametersByPath",
      "ssm:GetParameterHistory",
    ]
    not_resources = [
      "${local.ssm_parameter_arn}/${local.name}/${each.key}",
      "${local.ssm_parameter_arn}/${local.name}/${each.key}/*",
    ]
  }
}

# --- CPU機 --------------------------------------------------------------------

resource "aws_iam_role" "cpu" {
  name               = "${local.name}-cpu"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "cpu_ssm" {
  role       = aws_iam_role.cpu.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "cpu" {
  statement {
    sid = "PhotosReadWrite"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject", # バージョニングが有効なので、削除マーカーを置くだけ
      "s3:AbortMultipartUpload",
    ]
    resources = ["${aws_s3_bucket.photos.arn}/*"]
  }
  statement {
    # 無いオブジェクトを読んだときに、403 ではなく 404（NoSuchKey）を受け取るため
    sid       = "PhotosList"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.photos.arn]
  }
  statement {
    # 古いバージョンを消せると、侵害されたときに写真を復元できなくなる（ADR 0013）
    sid    = "DenyPermanentDelete"
    effect = "Deny"
    actions = [
      "s3:DeleteObjectVersion",
      "s3:PutBucketVersioning",
      "s3:PutLifecycleConfiguration",
      "s3:PutBucketPolicy",
      "s3:DeleteBucketPolicy",
    ]
    resources = [aws_s3_bucket.photos.arn, "${aws_s3_bucket.photos.arn}/*"]
  }
  statement {
    # query-embedder のモデルの重みと、デプロイの配布物（deploy/）を、デプロイ時にホストへ置く
    sid       = "ModelsRead"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = [aws_s3_bucket.models.arn, "${aws_s3_bucket.models.arn}/*"]
  }
  statement {
    sid     = "OwnParameters"
    actions = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
    resources = [
      "${local.ssm_parameter_arn}/${local.name}/cpu",
      "${local.ssm_parameter_arn}/${local.name}/cpu/*",
    ]
  }
}

resource "aws_iam_role_policy" "cpu" {
  name   = "${local.name}-cpu"
  role   = aws_iam_role.cpu.id
  policy = data.aws_iam_policy_document.cpu.json
}

resource "aws_iam_role_policy" "cpu_deny_other_parameters" {
  name   = "deny-other-parameters"
  role   = aws_iam_role.cpu.id
  policy = data.aws_iam_policy_document.deny_other_parameters["cpu"].json
}

resource "aws_iam_role_policy" "cpu_ecr_pull" {
  name   = "ecr-pull"
  role   = aws_iam_role.cpu.id
  policy = data.aws_iam_policy_document.ecr_pull["cpu"].json
}

resource "aws_iam_instance_profile" "cpu" {
  name = "${local.name}-cpu"
  role = aws_iam_role.cpu.name
}

# --- GPU機 --------------------------------------------------------------------

resource "aws_iam_role" "gpu" {
  name               = "${local.name}-gpu"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "gpu_ssm" {
  role       = aws_iam_role.gpu.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "gpu" {
  statement {
    # indexer は原本だけを読む。サムネイル・プレビューと、書き込み・削除の権限は持たせない
    sid       = "OriginalsRead"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.photos.arn}/originals/*"]
  }
  statement {
    sid       = "OriginalsList"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.photos.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["originals/*"]
    }
  }
  statement {
    sid       = "ModelsRead"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = [aws_s3_bucket.models.arn, "${aws_s3_bucket.models.arn}/*"]
  }
  statement {
    sid     = "OwnParameters"
    actions = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
    resources = [
      "${local.ssm_parameter_arn}/${local.name}/gpu",
      "${local.ssm_parameter_arn}/${local.name}/gpu/*",
    ]
  }
}

resource "aws_iam_role_policy" "gpu" {
  name   = "${local.name}-gpu"
  role   = aws_iam_role.gpu.id
  policy = data.aws_iam_policy_document.gpu.json
}

resource "aws_iam_role_policy" "gpu_deny_other_parameters" {
  name   = "deny-other-parameters"
  role   = aws_iam_role.gpu.id
  policy = data.aws_iam_policy_document.deny_other_parameters["gpu"].json
}

resource "aws_iam_role_policy" "gpu_ecr_pull" {
  name   = "ecr-pull"
  role   = aws_iam_role.gpu.id
  policy = data.aws_iam_policy_document.ecr_pull["gpu"].json
}

resource "aws_iam_instance_profile" "gpu" {
  name = "${local.name}-gpu"
  role = aws_iam_role.gpu.name
}
