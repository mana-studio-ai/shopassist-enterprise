# API Management Basic v2 en passerelle IA devant les modèles Foundry (module 7.2, option enable_apim, ≈ 0,24 €/h).
# Mêmes réglages que make azure-apim-up : identité managée vers les modèles, un produit et un quota de jetons par agent.
terraform {
  required_version = ">= 1.11"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
  }
}
variable "name" { type = string }
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "foundry_account_id" { type = string }
variable "foundry_account_name" { type = string }
variable "agent_tokens_per_minute" {
  type    = map(number)
  default = { orders = 3000, analyst = 600 }
}
variable "tags" {
  type    = map(string)
  default = {}
}
resource "azurerm_api_management" "this" {
  #checkov:skip=CKV_AZURE_107:Basic v2 sans intégration VNet, créé le temps du tournage
  #checkov:skip=CKV_AZURE_174:passerelle publique protégée par clé d'abonnement et quota de jetons
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  publisher_name      = "ShopAssist"
  publisher_email     = "formation@shopassist.local"
  sku_name            = "BasicV2_1"
  identity { type = "SystemAssigned" }
  tags = var.tags
}
resource "azurerm_role_assignment" "apim_calls_models" {
  scope                = var.foundry_account_id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = azurerm_api_management.this.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}
resource "azurerm_api_management_api" "foundry" {
  name                  = "foundry"
  resource_group_name   = var.resource_group_name
  api_management_name   = azurerm_api_management.this.name
  revision              = "1"
  display_name          = "Modèles Foundry (passerelle IA)"
  path                  = "foundry"
  protocols             = ["https"]
  service_url           = "https://${var.foundry_account_name}.openai.azure.com/openai"
  subscription_required = true
  subscription_key_parameter_names {
    header = "api-key"
    query  = "subscription-key"
  }
}
resource "azurerm_api_management_api_operation" "chat" {
  operation_id        = "chat"
  api_name            = azurerm_api_management_api.foundry.name
  api_management_name = azurerm_api_management.this.name
  resource_group_name = var.resource_group_name
  display_name        = "Chat completions"
  method              = "POST"
  url_template        = "/deployments/{deployment}/chat/completions"
  template_parameter {
    name     = "deployment"
    type     = "string"
    required = true
  }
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
        <llm-emit-token-metric namespace="shopassist">
          <dimension name="agent" value="@(context.Product.Id)" />
        </llm-emit-token-metric>
      </inbound>
      <backend><base /></backend>
      <outbound><base /></outbound>
      <on-error><base /></on-error>
    </policies>
  XML
}
resource "azurerm_api_management_product" "agent" {
  for_each              = var.agent_tokens_per_minute
  product_id            = "agent-${each.key}"
  api_management_name   = azurerm_api_management.this.name
  resource_group_name   = var.resource_group_name
  display_name          = "Agent ${each.key}"
  subscription_required = true
  approval_required     = false
  published             = true
}
resource "azurerm_api_management_product_api" "agent" {
  for_each            = var.agent_tokens_per_minute
  product_id          = azurerm_api_management_product.agent[each.key].product_id
  api_name            = azurerm_api_management_api.foundry.name
  api_management_name = azurerm_api_management.this.name
  resource_group_name = var.resource_group_name
}
resource "azurerm_api_management_product_policy" "agent" {
  for_each            = var.agent_tokens_per_minute
  product_id          = azurerm_api_management_product.agent[each.key].product_id
  api_management_name = azurerm_api_management.this.name
  resource_group_name = var.resource_group_name
  xml_content         = <<-XML
    <policies>
      <inbound>
        <base />
        <llm-token-limit counter-key="@(context.Subscription.Id)" tokens-per-minute="${each.value}"
          estimate-prompt-tokens="true" remaining-tokens-header-name="x-remaining-tokens" />
      </inbound>
      <backend><base /></backend>
      <outbound><base /></outbound>
      <on-error><base /></on-error>
    </policies>
  XML
}
resource "azurerm_api_management_subscription" "agent" {
  for_each            = var.agent_tokens_per_minute
  subscription_id     = "agent-${each.key}"
  api_management_name = azurerm_api_management.this.name
  resource_group_name = var.resource_group_name
  product_id          = azurerm_api_management_product.agent[each.key].id
  display_name        = "Agent ${each.key}"
  state               = "active"
}
output "gateway_url" { value = "${azurerm_api_management.this.gateway_url}/foundry" }
