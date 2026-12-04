# このプロジェクト専用の VPC。デフォルトVPCは nebou-ogori と共有しているので使わない（ADR 0016）。
# パブリックサブネットだけで、NAT Gateway は使わない（固定費がかかるため。infrastructure.md 4章）。
# インバウンドはセキュリティグループで閉じ、アクセスは Tailscale 経由にする。

locals {
  # GPU機の候補（g6・g5・g4dn）を、空きのある AZ で起動できるよう3つに分ける
  azs = {
    "ap-northeast-1a" = "10.42.0.0/20"
    "ap-northeast-1c" = "10.42.16.0/20"
    "ap-northeast-1d" = "10.42.32.0/20"
  }
}

resource "aws_vpc" "main" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = local.name }
}

resource "aws_subnet" "public" {
  for_each                = local.azs
  vpc_id                  = aws_vpc.main.id
  availability_zone       = each.key
  cidr_block              = each.value
  map_public_ip_on_launch = true # 稼働中だけパブリックIPv4を使う（Elastic IP は使わない）
  tags                    = { Name = "${local.name}-public-${each.key}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
  tags = { Name = "${local.name}-public" }
}

resource "aws_route_table_association" "public" {
  for_each       = aws_subnet.public
  subnet_id      = each.value.id
  route_table_id = aws_route_table.public.id
}

# S3 へのゲートウェイエンドポイント（追加料金なし）。写真用バケットのオブジェクト操作は、
# このエンドポイント経由だけを許可する（ADR 0011、s3.tf のバケットポリシー）
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.main.id
  service_name      = "com.amazonaws.${data.aws_region.current.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.public.id]
  tags              = { Name = "${local.name}-s3" }
}

# VPC を作ると自動でできる default セキュリティグループは、規則をすべて外して使わない
resource "aws_default_security_group" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "${local.name}-default-unused" }
}

# インバウンドはすべて閉じる。アウトバウンドは、パッケージの取得・Tailscale・SSM・S3 に使う
resource "aws_security_group" "node" {
  name        = "${local.name}-node"
  description = "VSL nodes (no inbound, access via Tailscale)"
  vpc_id      = aws_vpc.main.id
  tags        = { Name = "${local.name}-node" }
}

resource "aws_vpc_security_group_egress_rule" "node_all" {
  security_group_id = aws_security_group.node.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
  description       = "All outbound"
}
