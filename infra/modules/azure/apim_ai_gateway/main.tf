# API Management en passerelle IA devant Foundry : quota de tokens par agent, métriques (module 7.2)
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
variable "publisher_email" { type = string }
variable "foundry_endpoint" { type = string }
variable "tokens_per_minute" {
  type    = number
  default = 20000
}
resource "azurerm_api_management" "this" {
  name                = "apim-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  publisher_name      = "ShopAssist"
  publisher_email     = var.publisher_email
  sku_name            = "BasicV2_1"
  identity { type = "SystemAssigned" }
  tags = var.tags
}
resource "azurerm_api_management_api" "foundry" {
  name                  = "foundry"
  resource_group_name   = var.resource_group_name
  api_management_name   = azurerm_api_management.this.name
  revision              = "1"
  display_name          = "Foundry (passerelle IA)"
  path                  = "foundry"
  protocols             = ["https"]
  service_url           = var.foundry_endpoint
  subscription_required = false
}
resource "azurerm_api_management_api_policy" "foundry" {
  api_name            = azurerm_api_management_api.foundry.name
  api_management_name = azurerm_api_management.this.name
  resource_group_name = var.resource_group_name
  xml_content         = <<-XML
    <policies>
      <inbound>
        <base />
        <authentication-managed-identity resource="https://cognitiveservices.azure.com" />
        <llm-token-limit counter-key="@(context.Request.Headers.GetValueOrDefault(&quot;x-agent-id&quot;,&quot;anonymous&quot;))"
                         tokens-per-minute="${var.tokens_per_minute}" estimate-prompt-tokens="true" />
        <llm-emit-token-metric namespace="shopassist">
          <dimension name="agent" value="@(context.Request.Headers.GetValueOrDefault(&quot;x-agent-id&quot;,&quot;anonymous&quot;))" />
        </llm-emit-token-metric>
      </inbound>
      <backend><base /></backend>
      <outbound><base /></outbound>
      <on-error><base /></on-error>
    </policies>
  XML
}
output "gateway_url" { value = "${azurerm_api_management.this.gateway_url}/foundry" }
output "principal_id" { value = azurerm_api_management.this.identity[0].principal_id }
