output "console_url" { value = module.console.console_url }
output "console_bucket" { value = module.console.bucket }
output "api_url" { value = module.api.api_url }
output "gateway_url" { value = module.agentcore.gateway_url }
output "runtime_arns" { value = module.agentcore.runtime_arns }
output "cognito_user_pool_id" { value = module.agentcore.cognito_user_pool_id }
output "cognito_client_id" { value = module.agentcore.cognito_client_id }
