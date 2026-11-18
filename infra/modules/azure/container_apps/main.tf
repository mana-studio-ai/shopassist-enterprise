# Environnement Container Apps (VNet) : serveur MCP (ingress interne) et API (ingress externe) — modules 6.5 et 6.7
terraform {
  required_version = ">= 1.11"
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
variable "subnet_id" { type = string }
variable "log_analytics_workspace_id" { type = string }
variable "apps" {
  type = map(object({ image = string, port = number, external = bool, env = map(string) }))
}
resource "azurerm_container_registry" "acr" {
  name                = substr(replace("acr${var.name}", "-", ""), 0, 50)
  resource_group_name = var.resource_group_name
  location            = var.location
  sku                 = "Basic"
  admin_enabled       = false
  tags                = var.tags
}
resource "azurerm_container_app_environment" "this" {
  name                       = "cae-${var.name}"
  resource_group_name        = var.resource_group_name
  location                   = var.location
  infrastructure_subnet_id   = var.subnet_id
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}
resource "azurerm_user_assigned_identity" "app" {
  for_each            = var.apps
  name                = "id-${var.name}-${each.key}"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}
resource "azurerm_role_assignment" "acr_pull" {
  for_each             = var.apps
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app[each.key].principal_id
}
resource "azurerm_container_app" "app" {
  for_each                     = var.apps
  name                         = "ca-${var.name}-${each.key}"
  resource_group_name          = var.resource_group_name
  container_app_environment_id = azurerm_container_app_environment.this.id
  revision_mode                = "Multiple"
  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app[each.key].id]
  }
  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.app[each.key].id
  }
  ingress {
    external_enabled = each.value.external
    target_port      = each.value.port
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = 0
    max_replicas = 5
    container {
      name   = each.key
      image  = each.value.image
      cpu    = 0.5
      memory = "1Gi"
      dynamic "env" {
        for_each = merge(each.value.env, { AZURE_CLIENT_ID = azurerm_user_assigned_identity.app[each.key].client_id })
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
  tags       = var.tags
  depends_on = [azurerm_role_assignment.acr_pull]
}
output "acr_login_server" { value = azurerm_container_registry.acr.login_server }
output "fqdns" { value = { for k, a in azurerm_container_app.app : k => a.ingress[0].fqdn } }
output "principal_ids" { value = { for k, i in azurerm_user_assigned_identity.app : k => i.principal_id } }
