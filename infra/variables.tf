variable "profile" {
  type    = string
  default = "iam-projects"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "zone_name" {
  type    = string
  default = "summifai.net"
}

variable "subdomain" {
  type    = string
  default = "mcpeers"
}

variable "instance_type" {
  type    = string
  default = "t4g.small"
}

variable "image_tag" {
  type    = string
  default = "latest"
}

variable "alert_email" {
  type        = string
  default     = ""
  description = "Mail para las alertas de presupuesto; vacío = sin presupuesto"
}

variable "budget_usd" {
  type    = string
  default = "20"
}
