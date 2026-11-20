# Key Vault Standard, autorisation RBAC (module 7.3, option enable_key_vault). Même nom que make azure-kv-up.
terraform {
  required_version = ">= 1.11"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
  }
}
variable "name" {
  type        = string
  description = "Nom global (≤ 24 caractères) : kv-shopassist-<8 caractères du SHA-1 de l'ID d'abonnement>"
}
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "tenant_id" { type = string }
variable "admin_object_id" { type = string }
variable "allowed_ip" {
  type        = string
  default     = null
  description = "7.3 avec Private Endpoint : seule adresse publique admise (poste d'administration, pour Terraform)"
}
variable "secrets" {
  type      = map(string)
  sensitive = true
  default   = {}
}
variable "secret_readers" {
  type        = map(string)
  description = "Identités autorisées à lire les secrets (Key Vault Secrets User) : clé lisible -> principal_id"
  default     = {}
}
variable "tags" {
  type    = map(string)
  default = {}
}
resource "azurerm_key_vault" "this" {
  #checkov:skip=CKV_AZURE_110:formation, purge à la destruction
  #checkov:skip=CKV_AZURE_42:formation, purge à la destruction (suppression réversible 7 jours)
  #checkov:skip=CKV2_AZURE_32:Private Endpoint en option (enable_private_endpoint, module network)
  name                          = var.name
  resource_group_name           = var.resource_group_name
  location                      = var.location
  tenant_id                     = var.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  purge_protection_enabled      = false
  soft_delete_retention_days    = 7
  public_network_access_enabled = true
  dynamic "network_acls" { # Private Endpoint : tout est refusé sauf le VNet et l'adresse du poste d'administration
    for_each = var.allowed_ip == null ? [] : [var.allowed_ip]
    content {
      default_action = "Deny"
      bypass         = "None"
      ip_rules       = [network_acls.value]
    }
  }
  tags = var.tags
}
resource "azurerm_role_assignment" "admin" { # le compte qui lance Terraform écrit les secrets
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = var.admin_object_id
}
resource "azurerm_key_vault_secret" "secret" {
  #checkov:skip=CKV_AZURE_41:clé fictive de démonstration, sans échéance
  for_each     = nonsensitive(toset(keys(var.secrets)))
  name         = each.key
  value        = var.secrets[each.key]
  key_vault_id = azurerm_key_vault.this.id
  content_type = "text/plain"
  depends_on   = [azurerm_role_assignment.admin]
}
resource "azurerm_role_assignment" "reader" {
  for_each             = var.secret_readers
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = each.value
  principal_type       = "ServicePrincipal"
}
output "id" { value = azurerm_key_vault.this.id }
output "uri" { value = azurerm_key_vault.this.vault_uri }
