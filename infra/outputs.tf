output "url" {
  value = "https://${local.domain}"
}

output "instance_id" {
  value = aws_instance.gateway.id
}

output "public_ip" {
  value = aws_eip.gateway.public_ip
}

output "ecr_repository" {
  value = aws_ecr_repository.gateway.repository_url
}
