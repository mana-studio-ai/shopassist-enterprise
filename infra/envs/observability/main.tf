# Grafana managé (Azure Managed Grafana) pour le tableau de bord unifié des trois clouds (module 13.2).
# Les sources CloudWatch et Google Cloud Monitoring sont provisionnées par scripts/grafana_provision.py.
terraform {
  required_version = ">= 1.11"
  required_providers { azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" } }
  backend "azurerm" { key = "envs/observability/terraform.tfstate" }
}
provider "azurerm" {
  features {}
}
variable "location" {
  type    = string
  default = "swedencentral"
}
resource "azurerm_resource_group" "obs" {
  name     = "rg-shopassist-observability"
  location = var.location
}
resource "azurerm_dashboard_grafana" "this" {
  name                  = "grafana-shopassist"
  resource_group_name   = azurerm_resource_group.obs.name
  location              = var.location
  grafana_major_version = 11
  identity { type = "SystemAssigned" }
}
data "azurerm_subscription" "current" {}
resource "azurerm_role_assignment" "monitoring_reader" {
  scope                = data.azurerm_subscription.current.id
  role_definition_name = "Monitoring Reader"
  principal_id         = azurerm_dashboard_grafana.this.identity[0].principal_id
}
output "grafana_url" { value = azurerm_dashboard_grafana.this.endpoint }
