# Environnement Azure (vidéo 7.6) : le socle de la version manuelle du module 6, avec les mêmes noms.
#   terraform init -backend-config=../../backend-azure.hcl && terraform plan && terraform apply
# Terraform crée le socle (groupe, Foundry, modèles, guardrail, Search, supervision, Container Apps, stockage de la
# Console). azd et les commandes make déploient ensuite ce qui vit dans le plan de données : hosted agents, toolbox,
# mémoire, index, serveur MCP, API et Console (make azure-after-terraform, puis make azure-agents-deploy).
# Options payantes désactivées par défaut : Key Vault + Private Endpoint (7.3), API Management (7.2).

provider "azurerm" {
  features {
    cognitive_account { purge_soft_delete_on_destroy = true }
    key_vault { purge_soft_delete_on_destroy = true }
    api_management { purge_soft_delete_on_destroy = true }
    # Les Container Apps et index créés par azd / make vivent dans ce groupe : destroy les emporte aussi.
    resource_group { prevent_deletion_if_contains_resources = false }
  }
  storage_use_azuread = true
}
provider "azapi" {}

data "azurerm_client_config" "me" {}

locals {
  name = "${var.project}-${var.environment}"
  tags = { Project = var.project, Environment = var.environment, ManagedBy = "terraform" }
  # Noms globaux dérivés de l'abonnement, comme les scripts (manual6.search_name, app67.storage_name, prod7.kv_name)
  sub_hash = sha1(data.azurerm_client_config.me.subscription_id)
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
  source                         = "../../modules/azure/foundry"
  name                           = local.name
  resource_group_name            = azurerm_resource_group.this.name
  location                       = var.location
  account_name                   = var.foundry_account_name
  project_name                   = var.foundry_project_name
  deployment_type                = var.deployment_type
  chat_main                      = var.chat_main
  chat_small                     = var.chat_small
  embedding                      = var.embedding
  app_insights_id                = module.monitoring.app_insights_id
  app_insights_connection_string = module.monitoring.connection_string
  tags                           = local.tags
}

module "search" {
  source              = "../../modules/azure/search"
  name                = "${var.project}-search-${substr(local.sub_hash, 0, 6)}"
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  readers             = { project = module.foundry.project_principal_id }
  tags                = local.tags
}

# 6.5 et 6.7 : environnement Container Apps (profil Consumption) ; orders-mcp et shopassist-api y sont déployés par
# make azure-mcp-deploy et make azure-api, une fois les images construites dans le registre créé par azd.
resource "azurerm_container_app_environment" "this" {
  name                       = "cae-${local.name}"
  resource_group_name        = azurerm_resource_group.this.name
  location                   = var.location
  log_analytics_workspace_id = module.monitoring.workspace_id
  tags                       = local.tags
}

# 6.8 : Console sur le site statique d'un compte de stockage (Static Web Apps n'accepte plus de clients en West Europe)
resource "azurerm_storage_account" "console" {
  #checkov:skip=CKV_AZURE_33:site statique, pas de file d'attente
  #checkov:skip=CKV2_AZURE_1:formation, clés gérées par Microsoft
  #checkov:skip=CKV2_AZURE_33:site statique public en HTTPS (7.3 : Private Endpoint démontré sur le Key Vault)
  #checkov:skip=CKV_AZURE_59:le site statique est public par nature (conteneur $web), accès anonyme aux blobs désactivé
  #checkov:skip=CKV_AZURE_206:formation, LRS suffit pour un site reconstruit à chaque publication
  #checkov:skip=CKV2_AZURE_38:site reconstruit à chaque publication
  #checkov:skip=CKV2_AZURE_40:comme la version manuelle ; la publication passe par Entra (storage_use_azuread)
  #checkov:skip=CKV2_AZURE_41:aucune SAS émise
  #checkov:skip=CKV_AZURE_43:nom dérivé de l'abonnement, conforme (minuscules et chiffres, 20 caractères)
  name                            = "st${var.project}${substr(local.sub_hash, 0, 8)}"
  resource_group_name             = azurerm_resource_group.this.name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  account_kind                    = "StorageV2"
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  allow_nested_items_to_be_public = false
  tags                            = local.tags
}
resource "azurerm_storage_account_static_website" "console" {
  storage_account_id = azurerm_storage_account.console.id
  index_document     = "index.html"
  error_404_document = "index.html"
}
resource "azurerm_role_assignment" "console_publisher" { # make azure-console publie avec la session az (sans clé)
  scope                = azurerm_storage_account.console.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = data.azurerm_client_config.me.object_id
}

# --- Options payantes (désactivées par défaut) ---------------------------------------------------------
module "key_vault" { # 7.3
  count               = var.enable_key_vault || var.enable_private_endpoint ? 1 : 0
  source              = "../../modules/azure/key_vault"
  name                = "kv-${var.project}-${substr(local.sub_hash, 0, 8)}"
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  tenant_id           = data.azurerm_client_config.me.tenant_id
  admin_object_id     = data.azurerm_client_config.me.object_id
  allowed_ip          = var.enable_private_endpoint ? var.admin_ip : null
  secrets             = var.carrier_api_key == null ? {} : { carrier-api-key = var.carrier_api_key }
  tags                = local.tags
}

module "network" { # 7.3 : ≈ 0,01 €/h par Private Endpoint + 0,45 €/mois par zone DNS
  count               = var.enable_private_endpoint ? 1 : 0
  source              = "../../modules/azure/network"
  name                = local.name
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  private_targets = {
    kv = { id = module.key_vault[0].id, subresource = "vault", dns_zone = "privatelink.vaultcore.azure.net" }
  }
  tags = local.tags
}

module "apim" { # 7.2 : Basic v2, ≈ 0,24 €/h
  count                = var.enable_apim ? 1 : 0
  source               = "../../modules/azure/apim_ai_gateway"
  name                 = "apim-${var.project}-${substr(local.sub_hash, 0, 6)}"
  resource_group_name  = azurerm_resource_group.this.name
  location             = var.location
  foundry_account_id   = module.foundry.account_id
  foundry_account_name = module.foundry.account_name
  tags                 = local.tags
}
