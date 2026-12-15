# Ressource Microsoft Foundry, projet, guardrail et déploiements Data Zone UE (modules 6.1, 6.2, 6.6, 7.4)
# Mêmes noms et réglages que la version manuelle (scripts/azure/manual6.py) : les commandes make restent valables.
terraform {
  required_version = ">= 1.11"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
    azapi   = { source = "azure/azapi", version = "~> 2.7" }
  }
}
variable "name" { type = string }
variable "account_name" {
  type    = string
  default = null
}
variable "project_name" {
  type    = string
  default = null
}
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "deployment_type" {
  type    = string
  default = "DataZoneStandard"
}
variable "chat_main" { type = object({ model = string, version = string, capacity = number }) }
variable "chat_small" { type = object({ model = string, version = string, capacity = number }) }
variable "embedding" { type = object({ model = string, version = string, capacity = number }) }
variable "app_insights_id" { type = string }
variable "app_insights_connection_string" {
  type      = string
  sensitive = true
}
variable "tags" {
  type    = map(string)
  default = {}
}

locals {
  harms = ["Hate", "Sexual", "Violence", "Selfharm"]
  # (nom ARM, source, bloquant) : identique à GUARDRAIL_CONTROLS de manual6.py
  controls = [
    ["Jailbreak", "Prompt", true], ["Indirect Attack", "Prompt", true], ["Task Adherence", "Prompt", false],
    ["Protected Material Text", "Completion", true], ["Protected Material Code", "Completion", false],
  ]
}

resource "azurerm_cognitive_account" "foundry" {
  #checkov:skip=CKV2_AZURE_22:formation, clés gérées par Microsoft
  #checkov:skip=CKV_AZURE_134:hosted agents, playground et poste de tournage (Private Endpoint démontré sur le Key Vault, 7.3)
  #checkov:skip=CKV_AZURE_236:comme la version manuelle (Foundry IQ) ; les scripts n'utilisent que des jetons Entra
  name                          = coalesce(var.account_name, "${var.name}-resource")
  resource_group_name           = var.resource_group_name
  location                      = var.location
  kind                          = "AIServices"
  sku_name                      = "S0"
  custom_subdomain_name         = coalesce(var.account_name, "${var.name}-resource")
  project_management_enabled    = true
  local_auth_enabled            = true # comme la version manuelle ; les scripts n'utilisent que des jetons Entra
  public_network_access_enabled = true # hosted agents, playground et poste de tournage (7.3 : Private Endpoint en option)
  identity { type = "SystemAssigned" }
  tags = var.tags
}

resource "azapi_resource" "project" {
  type      = "Microsoft.CognitiveServices/accounts/projects@2025-06-01"
  name      = coalesce(var.project_name, var.name)
  parent_id = azurerm_cognitive_account.foundry.id
  location  = var.location
  identity { type = "SystemAssigned" }
  body = { properties = { displayName = var.name } }
  tags = var.tags
}

# 6.2 : liste de blocage des numéros de carte (expression régulière) et guardrail
resource "azapi_resource" "blocklist" {
  type      = "Microsoft.CognitiveServices/accounts/raiBlocklists@2025-06-01"
  name      = "cartes-bancaires"
  parent_id = azurerm_cognitive_account.foundry.id
  body      = { properties = { description = "Numéros de carte bancaire" } }
}
# L'élément est ajouté par l'action addRaiBlocklistItems : le GET de contrôle d'existence d'azapi_resource sur
# raiBlocklistItems répond 400 sans corps (constaté le 21/11/2026).
resource "azapi_resource_action" "blocklist_card" {
  type        = "Microsoft.CognitiveServices/accounts/raiBlocklists@2025-06-01"
  resource_id = azapi_resource.blocklist.id
  action      = "addRaiBlocklistItems"
  method      = "POST"
  body        = [{ name = "numero-carte", properties = { pattern = "\\b\\d(?:[ -]?\\d){12,18}\\b", isRegex = true } }]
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
        [for pair in setproduct(local.harms, ["Prompt", "Completion"]) :
        { name = pair[0], source = pair[1], blocking = true, enabled = true, severityThreshold = "Medium" }],
        [for c in local.controls : { name = c[0], source = c[1], blocking = c[2], enabled = true }]
      )
      customBlocklists = [for s in ["Prompt", "Completion"] :
      { blocklistName = azapi_resource.blocklist.name, blocking = true, source = s }]
    }
  }
  depends_on = [azapi_resource_action.blocklist_card]
}

# 6.1 : déploiements en série (Azure refuse deux opérations simultanées sur la même ressource)
resource "azurerm_cognitive_deployment" "chat_main" {
  name                   = "chat-main-eu"
  cognitive_account_id   = azurerm_cognitive_account.foundry.id
  rai_policy_name        = azapi_resource.guardrail.name
  version_upgrade_option = "OnceCurrentVersionExpired"
  model {
    format  = "OpenAI"
    name    = var.chat_main.model
    version = var.chat_main.version
  }
  sku {
    name     = var.deployment_type
    capacity = var.chat_main.capacity
  }
}
resource "azurerm_cognitive_deployment" "chat_small" {
  name                   = "chat-small-eu"
  cognitive_account_id   = azurerm_cognitive_account.foundry.id
  rai_policy_name        = azapi_resource.guardrail.name
  version_upgrade_option = "OnceCurrentVersionExpired"
  model {
    format  = "OpenAI"
    name    = var.chat_small.model
    version = var.chat_small.version
  }
  sku {
    name     = var.deployment_type
    capacity = var.chat_small.capacity
  }
  depends_on = [azurerm_cognitive_deployment.chat_main]
}
resource "azurerm_cognitive_deployment" "embedding" {
  name                   = "embed-eu"
  cognitive_account_id   = azurerm_cognitive_account.foundry.id
  version_upgrade_option = "OnceCurrentVersionExpired"
  model {
    format  = "OpenAI"
    name    = var.embedding.model
    version = var.embedding.version
  }
  sku {
    name     = var.deployment_type
    capacity = var.embedding.capacity
  }
  depends_on = [azurerm_cognitive_deployment.chat_small]
}

# 6.6 : l'identité du projet extrait les souvenirs (Foundry Memory) avec les modèles de la ressource
resource "azurerm_role_assignment" "project_uses_models" {
  scope                = azurerm_cognitive_account.foundry.id
  role_definition_name = "Foundry User"
  principal_id         = azapi_resource.project.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

# 7.4 : Application Insights relié au projet (onglet Traces, playground)
resource "azapi_resource" "app_insights_connection" {
  type      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01"
  name      = "appi-${var.name}"
  parent_id = azapi_resource.project.id
  body = {
    properties = {
      category      = "AppInsights"
      target        = var.app_insights_id
      authType      = "ApiKey"
      isSharedToAll = true
      credentials   = { key = var.app_insights_connection_string }
      metadata      = { ApiType = "Azure", ResourceId = var.app_insights_id }
    }
  }
  schema_validation_enabled = false
}

# 7.6 : les hosted agents exigent un capability host « Agents » au niveau du compte, avec l'hébergement public activé.
# Sans lui, les agents se créent mais leurs points d'accès répondent « Project not found ». Le portail le crée
# automatiquement ; azurerm ne le fait pas. Une mise à jour n'est pas possible : le remplacer en cas de changement.
resource "azapi_resource" "capability_host" {
  type                      = "Microsoft.CognitiveServices/accounts/capabilityHosts@2025-10-01-preview"
  name                      = "agents"
  parent_id                 = azurerm_cognitive_account.foundry.id
  body                      = { properties = { capabilityHostKind = "Agents", enablePublicHostingEnvironment = true } }
  schema_validation_enabled = false
  depends_on                = [azapi_resource.project]
}

output "account_id" { value = azurerm_cognitive_account.foundry.id }
output "account_name" { value = azurerm_cognitive_account.foundry.name }
output "project_id" { value = azapi_resource.project.id }
output "project_principal_id" { value = azapi_resource.project.identity[0].principal_id }
output "project_endpoint" { value = "https://${azurerm_cognitive_account.foundry.custom_subdomain_name}.services.ai.azure.com/api/projects/${coalesce(var.project_name, var.name)}" }
