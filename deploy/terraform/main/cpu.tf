# Phase 1 の CPU機（ADR 0014）。web・api・query-embedder・thumbnailer・PostgreSQL・Qdrant を Compose で動かす。
# 使う時だけ起動し、使わない時は停止する（EBS は残る）。
#
# - データ（Docker のイメージ・ボリューム）は別の EBS に置く。インスタンスを作り直してもデータを引き継げる
# - インバウンドは開けない。アクセスは Tailscale、管理は SSM（SSH は使わない）
# - 起動時の準備は cpu-user-data.sh.tftpl（初回の起動時だけ実行される）

variable "cpu_instance_type" {
  description = "Phase 0b の実測で決めた（experiments/phase0b/README.md）"
  type        = string
  default     = "m7i.xlarge"
}

variable "cpu_az" {
  description = "CPU機とデータ用 EBS を置く AZ。EBS は AZ をまたげないので、両方を同じ AZ に置く"
  type        = string
  default     = "ap-northeast-1a"
}

variable "cpu_data_volume_gb" {
  description = "データ用 EBS の容量。Docker のイメージ（ML のイメージは数GB）、モデルの重み、PostgreSQL、Qdrant を置く"
  type        = number
  default     = 40
}

# Amazon Linux 2023。AWS CLI と SSM エージェントが最初から入っている
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_ebs_volume" "cpu_data" {
  availability_zone = var.cpu_az
  size              = var.cpu_data_volume_gb
  type              = "gp3"
  encrypted         = true
  tags              = { Name = "${local.name}-cpu-data" }

  # PostgreSQL（除外の記録などのメタデータ）が入るので、誤って消さない
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_instance" "cpu" {
  ami                    = data.aws_ssm_parameter.al2023.insecure_value
  instance_type          = var.cpu_instance_type
  subnet_id              = aws_subnet.public[var.cpu_az].id
  vpc_security_group_ids = [aws_security_group.node.id]
  iam_instance_profile   = aws_iam_instance_profile.cpu.name

  # IMDSv2 を必須にし、ホップ制限を2にする。api・thumbnailer のコンテナがロールを使うため。
  # それ以外のコンテナからは iptables で遮断する（ADR 0015）
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
    instance_metadata_tags      = "disabled"
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = 16
    encrypted             = true
    delete_on_termination = true
    tags                  = { Name = "${local.name}-cpu-root" }
  }

  user_data = templatefile("${path.module}/cpu-user-data.sh.tftpl", {
    region         = data.aws_region.current.region
    data_volume_id = aws_ebs_volume.cpu_data.id
  })

  tags = { Name = "${local.name}-cpu" }

  lifecycle {
    # 新しい AMI が出るたびに作り直されないようにする。更新するときは -replace で作り直す
    ignore_changes = [ami]
  }
}

resource "aws_volume_attachment" "cpu_data" {
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.cpu_data.id
  instance_id = aws_instance.cpu.id
  # 外す前にインスタンスを止め、書き込み中のデータを壊さない
  stop_instance_before_detaching = true
}

output "cpu_instance_id" {
  value = aws_instance.cpu.id
}

output "cpu_data_volume_id" {
  value = aws_ebs_volume.cpu_data.id
}
