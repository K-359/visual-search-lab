# コンテナイメージを置く ECR（ADR 0009）。Mac でビルドして push し、CPU機・GPU機が pull する。
# デプロイではタグではなくダイジェストで指定する（security.md「サプライチェーン」）

locals {
  # app: api・thumbnailer、ml: query-embedder・indexer、web: SPA と nginx
  ecr_repos = toset(["app", "ml", "web"])
}

resource "aws_ecr_repository" "this" {
  for_each = local.ecr_repos
  name     = "${local.name}/${each.key}"

  # 同じタグで別の中身を上書きできないようにする
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

# 容量課金を抑えるため、古いイメージを消す。ml は数GBある
resource "aws_ecr_lifecycle_policy" "this" {
  for_each   = aws_ecr_repository.this
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "直近5個だけ残す"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 5
      }
      action = { type = "expire" }
    }]
  })
}

output "ecr_registry" {
  value = split("/", aws_ecr_repository.this["app"].repository_url)[0]
}
