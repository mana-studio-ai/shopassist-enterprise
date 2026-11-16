output "resource_group" { value = azurerm_resource_group.this.name }
output "foundry_project_endpoint" { value = module.foundry.project_endpoint }
output "api_url" { value = "https://${module.container_apps.fqdns["api"]}" }
output "mcp_internal_url" { value = "https://${module.container_apps.fqdns["mcp"]}/mcp" }
output "acr_login_server" { value = module.container_apps.acr_login_server }
output "apim_gateway_url" { value = module.apim.gateway_url }
output "console_url" { value = module.console.console_url }
output "console_deployment_token" {
  value     = module.console.deployment_token
  sensitive = true
}
output "foundry_project_id" { value = module.foundry.project_id }
