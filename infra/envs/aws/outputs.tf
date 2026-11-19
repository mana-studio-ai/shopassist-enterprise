output "console_url" { value = module.console.console_url }
output "api_url" { value = module.api.api_url }
output "gateway_url" { value = module.agentcore.gateway_url }
# Lus par make aws-tf-env (fichier .aws-manual.env des commandes make aws-*) et make aws-tf-console
output "console_bucket" { value = module.console.bucket }
output "console_distribution_id" { value = module.console.distribution_id }
output "gateway_id" { value = module.agentcore.gateway_id }
output "policy_engine_id" { value = module.agentcore.policy_engine_id }
output "memory_id" { value = module.agentcore.memory_id }
output "code_interpreter_id" { value = module.agentcore.code_interpreter_id }
output "evaluation_config_id" { value = module.agentcore.evaluation_config_id }
output "knowledge_base_id" { value = module.knowledge_base.knowledge_base_id }
output "knowledge_data_source_id" { value = module.knowledge_base.data_source_id }
output "cognito_user_pool_id" { value = module.identity.user_pool_id }
output "cognito_client_id" { value = module.identity.console_client_id }
output "cognito_agents_client_id" { value = module.identity.agents_client_id }
output "images_bucket" { value = module.images.sources_bucket }
output "images_project" { value = module.images.build_project }
