variable "photo_noncurrent_days" {
  description = "写真用バケットで、削除・上書きされた古いバージョンを残す日数。バックアップの保持期間と揃える"
  type        = number
  default     = 30
}

output "vpc_id" {
  value = aws_vpc.main.id
}

output "subnet_ids" {
  value = { for az, s in aws_subnet.public : az => s.id }
}

output "s3_endpoint_id" {
  value = aws_vpc_endpoint.s3.id
}

output "security_group_id" {
  value = aws_security_group.node.id
}

output "photos_bucket" {
  value = aws_s3_bucket.photos.id
}

output "models_bucket" {
  value = aws_s3_bucket.models.id
}

output "cpu_instance_profile" {
  value = aws_iam_instance_profile.cpu.name
}

output "gpu_instance_profile" {
  value = aws_iam_instance_profile.gpu.name
}
