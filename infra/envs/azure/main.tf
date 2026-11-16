# Environnement Azure complet (module 7.6) : terraform init -backend-config=../../backend-azure.hcl
# Les hosted agents sont ensuite déployés par azd (infra/azure-agents), qui lit les sorties ci-dessous.
terraform {
  required_version = ">= 1.11"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
    azapi   = { source = "azure/azapi", version = "~> 2.7" }
  }
  backend "azurerm" { key = "envs/azure/terraform.tfstate" }
}

provider "azurerm" {
  features {
    key_vault { purge_soft_delete_on_destroy = true }
  }
  storage_use_azuread = true
}
provider "azapi" {}

data "azurerm_client_config" "me" {}

locals {
  name = "${var.project}-${var.environment}"
  tags = { Project = var.project, Environment = var.environment, ManagedBy = "terraform" }
}

resource "azurerm_resource_group" "this" {
  name     = "rg-${local.name}"
  location = var.location
  tags     = local.tags
}

module "monitoring" {
  source              = "../../modules/azure/monitoring"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  tags                = local.tags
}

module "foundry" {
  source              = "../../modules/azure/foundry"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  resource_group_id   = azurerm_resource_group.this.id
  location            = var.location
  deployment_type     = var.deployment_type
  models              = var.models
  tags                = local.tags
}

module "search" {
  source              = "../../modules/azure/search"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  docs_path           = "${path.root}/../../../docs/knowledge"
  tags                = local.tags
}

module "key_vault" {
  source              = "../../modules/azure/key_vault"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  tenant_id           = data.azurerm_client_config.me.tenant_id
  secrets             = { carrier-api-key = var.carrier_api_key }
  tags                = local.tags
}

module "network" {
  source              = "../../modules/azure/network"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  private_targets = {
    foundry  = { id = module.foundry.account_id, subresource = "account", dns_zone = "privatelink.cognitiveservices.azure.com" }
    search   = { id = module.search.search_id, subresource = "searchService", dns_zone = "privatelink.search.windows.net" }
    storage  = { id = module.search.storage_id, subresource = "blob", dns_zone = "privatelink.blob.core.windows.net" }
    keyvault = { id = module.key_vault.id, subresource = "vault", dns_zone = "privatelink.vaultcore.azure.net" }
  }
  tags = local.tags
}

module "container_apps" {
  source                     = "../../modules/azure/container_apps"
  name                       = local.name
  resource_group_name        = azurerm_resource_group.this.name
  location                   = var.location
  subnet_id                  = module.network.apps_subnet_id
  log_analytics_workspace_id = module.monitoring.workspace_id
  apps = {
    mcp = { image = "${var.acr_image_prefix}/shopassist-mcp-orders:${var.image_tag}", port = 8100, external = false,
    env = { STRICT_IDENTITY = "true" } }
    api = { image = "${var.acr_image_prefix}/shopassist-api:${var.image_tag}", port = 8080, external = true,
    env = { CLOUD = "azure", FOUNDRY_PROJECT_ENDPOINT = module.foundry.project_endpoint, ORCHESTRATOR_AGENT = "orchestrator" } }
  }
  tags = local.tags
}

module "apim" {
  source              = "../../modules/azure/apim_ai_gateway"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  publisher_email     = var.alert_email
  foundry_endpoint    = "https://${module.foundry.account_name}.cognitiveservices.azure.com/openai"
  tags                = local.tags
}

module "console" {
  source              = "../../modules/azure/static_web_app"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  tags                = local.tags
}

# --- RBAC au moindre privilège (module 7.1) -----------------------------------------------------------
resource "azurerm_role_assignment" "api_uses_agents" {
  scope                = module.foundry.account_id
  role_definition_name = "Azure AI User"
  principal_id         = module.container_apps.principal_ids["api"]
}
resource "azurerm_role_assignment" "apim_calls_models" {
  scope                = module.foundry.account_id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = module.apim.principal_id
}
resource "azurerm_role_assignment" "foundry_reads_index" {
  scope                = module.search.search_id
  role_definition_name = "Search Index Data Reader"
  principal_id         = module.foundry.principal_id
}
