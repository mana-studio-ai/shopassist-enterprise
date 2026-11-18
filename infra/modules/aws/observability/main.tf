# Observabilité : journaux, recherche de transactions (traces OpenTelemetry d'AgentCore), budget (modules 0.4 et 5.4)
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}
variable "name" { type = string }
variable "alert_email" { type = string }
variable "monthly_budget_eur" {
  type    = number
  default = 30
}
variable "tags" {
  type    = map(string)
  default = {}
}
resource "aws_cloudwatch_log_group" "spans" {
  name              = "aws/spans"
  retention_in_days = 90
  tags              = var.tags
}
resource "aws_xray_trace_segment_destination" "logs" {
  destination = "CloudWatchLogs"
}
resource "aws_budgets_budget" "monthly" {
  name         = "${var.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_eur)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_filter {
    name   = "TagKeyValue"
    values = ["user:Project$shopassist"]
  }
  dynamic "notification" {
    for_each = [50, 80, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alert_email]
    }
  }
}
