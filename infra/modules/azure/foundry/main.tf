# Ressource Microsoft Foundry, projet, déploiements Data Zone et guardrail (modules 6.1, 6.2, 7.5)
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
    azapi   = { source = "azure/azapi", version = "~> 2.7" }
  }
}
variable "name" { type = string }
variable "resource_group_name" { type = string }
variable "resource_group_id" { type = string }
variable "location" { type = string }
variable "deployment_type" {
  type    = string
  default = "DataZoneStandard"
}
variable "models" {
  type        = map(object({ name = string, version = string, capacity = number }))
  description = "Déploiements : chat-main-eu et chat-small-eu"
}
variable "public_network_access" {
  type    = bool
  default = false
}
variable "tags" {
  type    = map(string)
  default = {}
}
resource "azurerm_cognitive_account" "foundry" {
  name                          = "aif-${var.name}"
  resource_group_name           = var.resource_group_name
  location                      = var.location
  kind                          = "AIServices"
  sku_name                      = "S0"
  custom_subdomain_name         = "aif-${var.name}"
  project_management_enabled    = true
  local_auth_enabled            = false
  public_network_access_enabled = var.public_network_access
  identity { type = "SystemAssigned" }
  tags = var.tags
}
# Les projets Foundry récents passent par azapi (cf. vidéo 3.5) ; version d'API figée dans versions.md.
resource "azapi_resource" "project" {
  type      = "Microsoft.CognitiveServices/accounts/projects@2025-06-01"
  name      = var.name
  parent_id = azurerm_cognitive_account.foundry.id
  location  = var.location
  identity { type = "SystemAssigned" }
  body = { properties = { displayName = "ShopAssist ${var.name}" } }
}
resource "azapi_resource" "guardrail" {
  type      = "Microsoft.CognitiveServices/accounts/raiPolicies@2025-06-01"
  name      = "shopassist-guardrail"
  parent_id = azurerm_cognitive_account.foundry.id
  body = {
    properties = {
      basePolicyName = "Microsoft.DefaultV2"
      mode           = "Blocking"
      contentFilters = concat(
        [for c in ["Hate", "Sexual", "Violence", "Selfharm"] : { name = c, severityThreshold = "Medium", blocking = true, enabled = true, source = "Prompt" }],
        [for c in ["Hate", "Sexual", "Violence", "Selfharm"] : { name = c, severityThreshold = "Medium", blocking = true, enabled = true, source = "Completion" }],
        [{ name = "Jailbreak", blocking = true, enabled = true, source = "Prompt" },
        { name = "Indirect Attack", blocking = true, enabled = true, source = "Prompt" }]
      )
    }
  }
}
resource "azurerm_cognitive_deployment" "model" {
  for_each             = var.models
  name                 = each.key
  cognitive_account_id = azurerm_cognitive_account.foundry.id
  rai_policy_name      = azapi_resource.guardrail.name
  model {
    format  = "OpenAI"
    name    = each.value.name
    version = each.value.version
  }
  sku {
    name     = var.deployment_type
    capacity = each.value.capacity
  }
}
output "account_id" { value = azurerm_cognitive_account.foundry.id }
output "account_name" { value = azurerm_cognitive_account.foundry.name }
output "principal_id" { value = azurerm_cognitive_account.foundry.identity[0].principal_id }
output "project_id" { value = azapi_resource.project.id }
output "project_endpoint" { value = "https://${azurerm_cognitive_account.foundry.custom_subdomain_name}.services.ai.azure.com/api/projects/${var.name}" }
