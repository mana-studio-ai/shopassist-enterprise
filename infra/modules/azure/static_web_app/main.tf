# Console sur Azure Static Web Apps, plan gratuit (module 6.8)
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
    azapi   = { source = "azure/azapi", version = "~> 2.7" }
  }
}
variable "name" { type = string }
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}
resource "azurerm_static_web_app" "console" {
  name                = "swa-${var.name}"
  resource_group_name = var.resource_group_name
  location            = "westeurope"
  sku_tier            = "Free"
  tags                = var.tags
}
output "console_url" { value = "https://${azurerm_static_web_app.console.default_host_name}" }
output "deployment_token" {
  value     = azurerm_static_web_app.console.api_key
  sensitive = true
}
