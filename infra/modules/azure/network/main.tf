# Réseau privé minimal (module 7.3, option enable_private_endpoint) : VNet, sous-réseau des Private Endpoints,
# zones DNS privées et un Private Endpoint par cible (≈ 0,01 €/h chacun). Mêmes noms que make azure-pe-up.
terraform {
  required_version = ">= 1.11"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
  }
}
variable "name" { type = string }
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "private_targets" {
  type        = map(object({ id = string, subresource = string, dns_zone = string }))
  description = "Ressources exposées en privé (formation : le Key Vault seul)"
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
  address_space       = ["10.20.0.0/16"]
  tags                = var.tags
}
resource "azurerm_subnet" "endpoints" {
  name                 = "snet-private-endpoints"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = ["10.20.1.0/24"]
}
resource "azurerm_network_security_group" "endpoints" { # gratuit : aucun flux entrant depuis Internet
  name                = "nsg-private-endpoints"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}
resource "azurerm_subnet_network_security_group_association" "endpoints" {
  subnet_id                 = azurerm_subnet.endpoints.id
  network_security_group_id = azurerm_network_security_group.endpoints.id
}
resource "azurerm_private_dns_zone" "zone" {
  for_each            = toset([for t in values(var.private_targets) : t.dns_zone])
  name                = each.key
  resource_group_name = var.resource_group_name
  tags                = var.tags
}
resource "azurerm_private_dns_zone_virtual_network_link" "link" {
  for_each              = azurerm_private_dns_zone.zone
  name                  = "link-shopassist"
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = each.value.name
  virtual_network_id    = azurerm_virtual_network.this.id
  tags                  = var.tags
}
resource "azurerm_private_endpoint" "pe" {
  for_each            = var.private_targets
  name                = "pe-${each.key}-shopassist"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = azurerm_subnet.endpoints.id
  private_service_connection {
    name                           = each.key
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
output "vnet_id" { value = azurerm_virtual_network.this.id }
output "private_ips" { value = { for k, p in azurerm_private_endpoint.pe : k => p.private_service_connection[0].private_ip_address } }
