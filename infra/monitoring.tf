resource "aws_cloudwatch_log_group" "app" {
  name              = "/mcpeers/app"
  retention_in_days = 7
}

resource "aws_cloudwatch_log_group" "flow" {
  name              = "/mcpeers/vpc-flow"
  retention_in_days = 7
}

resource "aws_cloudwatch_metric_alarm" "recover" {
  alarm_name          = "mcpeers-gateway-recover"
  alarm_description   = "Si falla el chequeo de sistema, AWS recupera la instancia en otro host"
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed_System"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  dimensions          = { InstanceId = aws_instance.gateway.id }
  alarm_actions       = ["arn:aws:automate:${var.region}:ec2:recover"]
}

resource "aws_budgets_budget" "mcpeers" {
  count        = var.alert_email == "" ? 0 : 1
  name         = "mcpeers-hackaiol"
  budget_type  = "COST"
  limit_amount = var.budget_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "TagKeyValue"
    values = ["user:project$mcpeers"]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 50
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}
