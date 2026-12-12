locals {
  domain   = "${var.subdomain}.${var.zone_name}"
  registry = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
  image    = "${aws_ecr_repository.gateway.repository_url}:${var.image_tag}"
}

resource "aws_ecr_repository" "gateway" {
  name                 = "mcpeers-gateway"
  image_tag_mutability = "MUTABLE"
  force_delete         = true
}

resource "aws_ecr_lifecycle_policy" "gateway" {
  repository = aws_ecr_repository.gateway.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Quedarse con las ultimas 5 imagenes"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
      action       = { type = "expire" }
    }]
  })
}

data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

resource "aws_instance" "gateway" {
  ami                    = data.aws_ssm_parameter.al2023_arm64.value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.gateway.id]
  iam_instance_profile   = aws_iam_instance_profile.gateway.name

  metadata_options {
    http_tokens   = "required"
    http_endpoint = "enabled"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 16
    encrypted   = true
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    region    = var.region
    registry  = local.registry
    image     = local.image
    domain    = local.domain
    compose   = file("${path.module}/../deploy/docker-compose.yml")
    caddyfile = file("${path.module}/../deploy/Caddyfile")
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
