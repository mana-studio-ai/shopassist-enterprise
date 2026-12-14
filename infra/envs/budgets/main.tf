# Budgets mensuels des trois clouds, avec alertes à 50, 80 et 100 % (module 14.3).
# Les budgets créés à la main au module 0.4 se reprennent avec terraform import (voir le README du module).

provider "aws" {
  region  = "eu-central-1"
  profile = var.aws_profile
}
provider "azurerm" {
  features {}
}
provider "google" {
  project               = var.gcp_project
  billing_project       = var.gcp_project
  user_project_override = true
}

variable "aws_profile" {
  type    = string
  default = "formation"
}
variable "gcp_project" { type = string }
variable "gcp_billing_account" {
  type        = string
  description = "Identifiant du compte de facturation (XXXXXX-XXXXXX-XXXXXX)"
}
variable "alert_emails" { type = list(string) }
variable "monthly_eur" {
  type    = number
  default = 30
}
variable "usd_per_eur" {
  type    = number
  default = 1.16
}
variable "thresholds" {
  type    = list(number)
  default = [50, 80, 100]
}
variable "start_date" {
  type        = string
  default     = "2026-12-01"
  description = "Premier jour du premier mois couvert (Azure l'exige)"
}

# --- AWS : AWS Budgets (montant en dollars, devise du compte) -------------------------------------------------------
resource "aws_budgets_budget" "monthly" {
  name         = "shopassist-formation"
  budget_type  = "COST"
  limit_amount = format("%.0f", var.monthly_eur * var.usd_per_eur)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = var.thresholds
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = var.alert_emails
    }
  }
  notification {                                   # prévision : prévenir avant de dépasser
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = var.alert_emails
  }
}

# --- Azure : budget de consommation de l'abonnement -----------------------------------------------------------------
data "azurerm_subscription" "current" {}

resource "azurerm_consumption_budget_subscription" "monthly" {
  name            = "budget-shopassist"
  subscription_id = data.azurerm_subscription.current.id
  amount          = var.monthly_eur
  time_grain      = "Monthly"
  time_period { start_date = "${var.start_date}T00:00:00Z" }

  dynamic "notification" {
    for_each = var.thresholds
    content {
      enabled        = true
      threshold      = notification.value
      operator       = "GreaterThan"
      threshold_type = "Actual"
      contact_emails = var.alert_emails
    }
  }
  notification {
    enabled        = true
    threshold      = 100
    operator       = "GreaterThan"
    threshold_type = "Forecasted"
    contact_emails = var.alert_emails
  }
}

# --- Google Cloud : budget du compte de facturation, limité au projet ------------------------------------------------
data "google_project" "this" { project_id = var.gcp_project }

resource "google_billing_budget" "monthly" {
  billing_account = var.gcp_billing_account
  display_name    = "shopassist-formation"
  budget_filter { projects = ["projects/${data.google_project.this.number}"] }
  amount {
    specified_amount {
      currency_code = "EUR"
      units         = tostring(var.monthly_eur)
    }
  }
  dynamic "threshold_rules" {
    for_each = var.thresholds
    content { threshold_percent = threshold_rules.value / 100 }
  }
  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "FORECASTED_SPEND"
  }
}

output "budgets" {
  value = { aws = aws_budgets_budget.monthly.name, azure = azurerm_consumption_budget_subscription.monthly.name,
            gcp = google_billing_budget.monthly.display_name }
}
