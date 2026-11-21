# Azure AI Search, niveau Free, pour Foundry IQ (module 6.3). Index et base de connaissances : make azure-kb-upload et
# make azure-kb-create (API de données de Search, authentification Entra), comme dans la version manuelle.
terraform {
  required_version = ">= 1.11"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
    azapi   = { source = "Azure/azapi" }
  }
}
variable "name" {
  type        = string
  description = "Nom global : shopassist-search-<6 premiers caractères du SHA-1 de l'ID d'abonnement> (manual6.search_name)"
}
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "readers" {
  type        = map(string)
  description = "Identités autorisées à lire l'index (Search Index Data Reader) : clé lisible -> principal_id"
  default     = {}
}
variable "tags" {
  type    = map(string)
  default = {}
}
resource "azurerm_search_service" "this" {
  #checkov:skip=CKV_AZURE_124:niveau Free, sans réseau privé (Private Endpoint démontré sur le Key Vault, 7.3)
  #checkov:skip=CKV_AZURE_207:niveau Free ; l'index est alimenté par l'API (make azure-kb-upload), pas par un indexeur
  #checkov:skip=CKV_AZURE_208:niveau Free, sans réplica
  #checkov:skip=CKV_AZURE_209:niveau Free, sans réplica
  name                          = var.name
  resource_group_name           = var.resource_group_name
  location                      = var.location
  sku                           = "free"
  local_authentication_enabled  = true # clés et Entra, comme la version manuelle ; les scripts n'utilisent que Entra
  authentication_failure_mode   = "http401WithBearerChallenge"
  public_network_access_enabled = true
  tags                          = var.tags
}
# 7.6 : Foundry IQ exige le classement sémantique (« Knowledge Base requires Semantic Search »). azurerm refuse
# semantic_search_sku sur le niveau Free ; l'API Azure l'accepte (offre gratuite, comme la version manuelle).
resource "azapi_update_resource" "semantic" {
  type        = "Microsoft.Search/searchServices@2025-05-01"
  resource_id = azurerm_search_service.this.id
  body        = { properties = { semanticSearch = "free" } }
}
resource "azurerm_role_assignment" "reader" {
  for_each             = var.readers
  scope                = azurerm_search_service.this.id
  role_definition_name = "Search Index Data Reader"
  principal_id         = each.value
  principal_type       = "ServicePrincipal"
}
output "search_id" { value = azurerm_search_service.this.id }
output "search_name" { value = azurerm_search_service.this.name }
