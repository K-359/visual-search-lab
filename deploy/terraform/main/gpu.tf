# GPU機の起動テンプレート（ADR 0014）。GPU機は使い捨てなので、インスタンスそのものは Terraform で持たない。
# deploy/aws/gpu-index.sh がこのテンプレートから起動し、indexer が終わると自分で終了（terminate）する。

data "aws_ssm_parameter" "dlami_gpu" {
  # NVIDIA ドライバー・Docker・NVIDIA Container Toolkit 入りの Amazon Linux 2023
  name = "/aws/service/deeplearning/ami/x86_64/base-oss-nvidia-driver-gpu-amazon-linux-2023/latest/ami-id"
}

resource "aws_launch_template" "gpu" {
  name                   = "${local.name}-gpu"
  image_id               = data.aws_ssm_parameter.dlami_gpu.insecure_value
  vpc_security_group_ids = [aws_security_group.node.id]
  update_default_version = true

  iam_instance_profile {
    name = aws_iam_instance_profile.gpu.name
  }

  # OS からシャットダウンしたら、停止ではなく削除する（EBS も一緒に消える）
  instance_initiated_shutdown_behavior = "terminate"

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2 # ADR 0015。GPU機には indexer しか置かない
    instance_metadata_tags      = "disabled"
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 100 # AMI は75GB。ml のイメージ（約6.5GB）とモデル（約5GB）を置く
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  # 消し忘れの安全装置。何があっても8時間で終了する
  user_data = base64encode(<<-EOT
    #!/bin/bash
    shutdown -h +480
  EOT
  )

  # 起動したインスタンスには provider の default_tags が付かないので、ここで付ける
  dynamic "tag_specifications" {
    for_each = toset(["instance", "volume", "network-interface"])
    content {
      resource_type = tag_specifications.value
      tags          = { Name = "${local.name}-gpu", project = "visual-search-lab" }
    }
  }
}

output "gpu_launch_template" {
  value = aws_launch_template.gpu.name
}
