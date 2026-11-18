# Réseau virtuel, sous-réseaux, zones DNS privées et Private Endpoints (module 7.3)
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
variable "private_targets" {
  type        = map(object({ id = string, subresource = string, dns_zone = string }))
  description = "Ressources à exposer en privé : Foundry, AI Search, Storage, Key Vault"
  default     = {}
}
variable "tags" {
  type    = map(string)
  default = {}
}
resource "azurerm_virtual_network" "this" {
  name                = "vnet-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  address_space       = ["10.50.0.0/16"]
  tags                = var.tags
}
resource "azurerm_subnet" "apps" {
  name                 = "snet-apps"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = ["10.50.0.0/23"]
  delegation {
    name = "aca"
    service_delegation { name = "Microsoft.App/environments" }
  }
}
resource "azurerm_subnet" "endpoints" {
  name                 = "snet-endpoints"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = ["10.50.2.0/24"]
}
resource "azurerm_private_dns_zone" "zone" {
  for_each            = toset([for t in values(var.private_targets) : t.dns_zone])
  name                = each.key
  resource_group_name = var.resource_group_name
  tags                = var.tags
}
resource "azurerm_private_dns_zone_virtual_network_link" "link" {
  for_each              = azurerm_private_dns_zone.zone
  name                  = "link-${replace(each.key, ".", "-")}"
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = each.value.name
  virtual_network_id    = azurerm_virtual_network.this.id
}
resource "azurerm_private_endpoint" "pe" {
  for_each            = var.private_targets
  name                = "pe-${each.key}"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = azurerm_subnet.endpoints.id
  private_service_connection {
    name                           = "psc-${each.key}"
    private_connection_resource_id = each.value.id
    subresource_names              = [each.value.subresource]
    is_manual_connection           = false
  }
  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [azurerm_private_dns_zone.zone[each.value.dns_zone].id]
  }
  tags = var.tags
}
output "apps_subnet_id" { value = azurerm_subnet.apps.id }
output "vnet_id" { value = azurerm_virtual_network.this.id }
