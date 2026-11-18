# Azure AI Search (niveau Basic, identité managée) + stockage des documents pour Foundry IQ (module 6.3)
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
variable "docs_path" { type = string }
resource "azurerm_search_service" "this" {
  name                          = "srch-${var.name}"
  resource_group_name           = var.resource_group_name
  location                      = var.location
  sku                           = "basic"
  local_authentication_enabled  = false
  public_network_access_enabled = false
  semantic_search_sku           = "free"
  identity { type = "SystemAssigned" }
  tags = var.tags
}
resource "azurerm_storage_account" "docs" {
  name                            = substr(replace("st${var.name}docs", "-", ""), 0, 24)
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  shared_access_key_enabled       = false
  allow_nested_items_to_be_public = false
  tags                            = var.tags
}
resource "azurerm_storage_container" "knowledge" {
  name               = "knowledge"
  storage_account_id = azurerm_storage_account.docs.id
}
resource "azurerm_storage_blob" "doc" {
  for_each               = fileset(var.docs_path, "*.md")
  name                   = each.value
  storage_account_name   = azurerm_storage_account.docs.name
  storage_container_name = azurerm_storage_container.knowledge.name
  type                   = "Block"
  source                 = "${var.docs_path}/${each.value}"
}
resource "azurerm_role_assignment" "search_reads_blobs" {
  scope                = azurerm_storage_account.docs.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = azurerm_search_service.this.identity[0].principal_id
}
# La base de connaissances Foundry IQ (knowledge source + knowledge base) est créée par l'API de
# Azure AI Search : script fourni appelé ici, idempotent.
resource "terraform_data" "foundry_iq" {
  triggers_replace = [azurerm_search_service.this.id, azurerm_storage_container.knowledge.id]
  provisioner "local-exec" {
    command = "python3 ${path.module}/../../../../scripts/azure/foundry_iq.py --search ${azurerm_search_service.this.name} --storage ${azurerm_storage_account.docs.id} --container knowledge --kb shopassist-kb"
  }
}
output "search_id" { value = azurerm_search_service.this.id }
output "search_endpoint" { value = "https://${azurerm_search_service.this.name}.search.windows.net" }
output "storage_id" { value = azurerm_storage_account.docs.id }
