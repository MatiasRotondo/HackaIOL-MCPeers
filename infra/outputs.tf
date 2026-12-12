output "url" {
  value = "https://${local.domain}"
}

output "instance_id" {
  value = aws_instance.gateway.id
}

output "public_ip" {
  value = aws_eip.gateway.public_ip
}

output "app_repository" {
  value = aws_ecr_repository.app.repository_url
}

output "caddy_repository" {
  value = aws_ecr_repository.caddy.repository_url
}

output "log_group" {
  value = aws_cloudwatch_log_group.app.name
}
