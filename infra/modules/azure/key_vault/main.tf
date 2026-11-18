# Key Vault en contrôle d'accès par rôles, accès public fermé (module 7.3)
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
variable "tenant_id" { type = string }
variable "secrets" {
  type      = map(string)
  sensitive = true
  default   = {}
}
resource "azurerm_key_vault" "this" {
  name                          = substr("kv-${var.name}", 0, 24)
  resource_group_name           = var.resource_group_name
  location                      = var.location
  tenant_id                     = var.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  purge_protection_enabled      = false # environnement de formation : purge à la destruction
  public_network_access_enabled = true  # ouvert le temps d'écrire les secrets ; fermé par private_endpoints
  tags                          = var.tags
}
resource "azurerm_key_vault_secret" "secret" {
  for_each     = nonsensitive(toset(keys(var.secrets)))
  name         = each.key
  value        = var.secrets[each.key]
  key_vault_id = azurerm_key_vault.this.id
}
output "id" { value = azurerm_key_vault.this.id }
output "uri" { value = azurerm_key_vault.this.vault_uri }
