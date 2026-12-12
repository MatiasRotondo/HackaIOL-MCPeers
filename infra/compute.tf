locals {
  domain      = "${var.subdomain}.${var.zone_name}"
  registry    = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
  app_image   = "${aws_ecr_repository.app.repository_url}:${var.image_tag}"
  caddy_image = "${aws_ecr_repository.caddy.repository_url}:${var.image_tag}"
  ecr_lifecycle = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Quedarse con las ultimas 5 imagenes"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
      action       = { type = "expire" }
    }]
  })
}

resource "aws_ecr_repository" "app" {
  name                 = "mcpeers-app"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecr_repository" "caddy" {
  name                 = "mcpeers-caddy"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy     = local.ecr_lifecycle
}

resource "aws_ecr_lifecycle_policy" "caddy" {
  repository = aws_ecr_repository.caddy.name
  policy     = local.ecr_lifecycle
}

data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

resource "aws_instance" "gateway" {
  ami                     = data.aws_ssm_parameter.al2023_arm64.value
  instance_type           = var.instance_type
  subnet_id               = aws_subnet.public.id
  vpc_security_group_ids  = [aws_security_group.gateway.id]
  iam_instance_profile    = aws_iam_instance_profile.gateway.name
  disable_api_termination = false
  monitoring              = false

  metadata_options {
    http_tokens                 = "required"
    http_endpoint               = "enabled"
    http_put_response_hop_limit = 1
    instance_metadata_tags      = "disabled"
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = 16
    encrypted             = true
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    region      = var.region
    registry    = local.registry
    app_image   = local.app_image
    caddy_image = local.caddy_image
    domain      = local.domain
    log_group   = aws_cloudwatch_log_group.app.name
  })

  lifecycle {
    ignore_changes = [ami, user_data]
  }

  tags = { Name = "mcpeers-gateway" }
}

resource "aws_eip" "gateway" {
  domain   = "vpc"
  instance = aws_instance.gateway.id
  tags     = { Name = "mcpeers-gateway" }

  depends_on = [aws_internet_gateway.main]
}

data "aws_route53_zone" "main" {
  name = var.zone_name
}

resource "aws_route53_record" "gateway" {
  zone_id = data.aws_route53_zone.main.zone_id
  name    = local.domain
  type    = "A"
  ttl     = 60
  records = [aws_eip.gateway.public_ip]
}

resource "aws_route53_record" "caa" {
  zone_id = data.aws_route53_zone.main.zone_id
  name    = local.domain
  type    = "CAA"
  ttl     = 300
  records = ["0 issue \"letsencrypt.org\""]
}
