# Bedrock AgentCore (modules 4 et 5) : runtimes des agents, passerelle d'outils, politiques, mémoire,
# interpréteur de code, identités et évaluations en ligne.
# Les noms d'arguments suivent le provider aws figé dans versions.md ; le job CI infra-check les valide.
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}

variable "name" { type = string }
variable "images" {
  type        = map(string)
  description = "Image ECR par runtime : orchestrator, orders, knowledge, refund, analyst, mcp-orders"
}
variable "protocols" {
  type = map(string)
  default = { orchestrator = "HTTP", orders = "A2A", knowledge = "A2A", refund = "A2A", analyst = "A2A",
  "mcp-orders" = "MCP" }
}
variable "environment" {
  type    = map(string)
  default = {}
}
variable "subnet_ids" { type = list(string) }
variable "security_group_ids" { type = list(string) }
variable "kms_key_arn" { type = string }
variable "model_arns" { type = list(string) }
variable "guardrail_arn" { type = string }
variable "carrier_api_key" {
  type      = string
  sensitive = true
  default   = "demo-carrier-key"
}
variable "carrier_openapi_path" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}

data "aws_region" "current" {}

# --- Identité entrante : annuaire Cognito des clients (jetons JWT vérifiés par Runtime et Gateway) ---------
resource "aws_cognito_user_pool" "customers" {
  name = "${var.name}-customers"
  tags = var.tags
}
resource "aws_cognito_user_pool_client" "console" {
  name                                 = "console"
  user_pool_id                         = aws_cognito_user_pool.customers.id
  explicit_auth_flows                  = ["ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_PASSWORD_AUTH"]
  allowed_oauth_flows_user_pool_client = false
}
locals {
  discovery_url = "https://cognito-idp.${data.aws_region.current.region}.amazonaws.com/${aws_cognito_user_pool.customers.id}/.well-known/openid-configuration"
}

# --- Rôle d'exécution par runtime, au moindre privilège -----------------------------------------------
resource "aws_iam_role" "runtime" {
  for_each = var.images
  name     = "${var.name}-${each.key}-runtime"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole" }] })
  tags = var.tags
}
resource "aws_iam_role_policy" "runtime" {
  for_each = var.images
  role     = aws_iam_role.runtime[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:ApplyGuardrail"],
      Resource = concat(var.model_arns, [var.guardrail_arn]) },
      { Effect = "Allow", Action = ["bedrock-agentcore:InvokeGateway"], Resource = [aws_bedrockagentcore_gateway.tools.gateway_arn] },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents", "xray:PutTraceSegments"], Resource = ["*"] },
      { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:GetAuthorizationToken"], Resource = ["*"] },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [var.kms_key_arn] }
    ]
  })
}

# --- Runtimes : un par composant, en mode VPC, protocole HTTP, A2A ou MCP ------------------------------
resource "aws_bedrockagentcore_agent_runtime" "this" {
  for_each           = var.images
  agent_runtime_name = replace("${var.name}_${each.key}", "-", "_")
  role_arn           = aws_iam_role.runtime[each.key].arn
  agent_runtime_artifact {
    container_configuration { container_uri = each.value }
  }
  network_configuration {
    network_mode = "VPC"
    network_mode_config {
      subnets         = var.subnet_ids
      security_groups = var.security_group_ids
    }
  }
  protocol_configuration { server_protocol = var.protocols[each.key] }
  environment_variables = merge(var.environment, { CLOUD = "aws", COMPONENT = each.key })
  dynamic "authorizer_configuration" {
    for_each = each.key == "orchestrator" ? [1] : []
    content {
      custom_jwt_authorizer {
        discovery_url   = local.discovery_url
        allowed_clients = [aws_cognito_user_pool_client.console.id]
      }
    }
  }
  tags = var.tags
}

# --- Passerelle d'outils : serveur MCP et API transporteur --------------------------------------------
resource "aws_iam_role" "gateway" {
  name = "${var.name}-gateway"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole" }] })
  tags = var.tags
}
resource "aws_bedrockagentcore_gateway" "tools" {
  name            = "${var.name}-gateway"
  role_arn        = aws_iam_role.gateway.arn
  protocol_type   = "MCP"
  authorizer_type = "CUSTOM_JWT"
  authorizer_configuration {
    custom_jwt_authorizer {
      discovery_url   = local.discovery_url
      allowed_clients = [aws_cognito_user_pool_client.console.id]
    }
  }
  protocol_configuration {
    mcp { search_type = "SEMANTIC" }
  }
  tags = var.tags
}
resource "aws_bedrockagentcore_api_key_credential_provider" "carrier" {
  name    = "${var.name}-carrier-api-key"
  api_key = var.carrier_api_key
}
resource "aws_bedrockagentcore_gateway_target" "orders" {
  name               = "orders-tools"
  gateway_identifier = aws_bedrockagentcore_gateway.tools.gateway_id
  target_configuration {
    mcp {
      mcp_server {
        endpoint = "https://bedrock-agentcore.${data.aws_region.current.region}.amazonaws.com/runtimes/${urlencode(aws_bedrockagentcore_agent_runtime.this["mcp-orders"].agent_runtime_arn)}/invocations"
      }
    }
  }
  credential_provider_configuration {
    gateway_iam_role {}
  }
}
resource "aws_bedrockagentcore_gateway_target" "carrier" {
  name               = "carrier-api"
  gateway_identifier = aws_bedrockagentcore_gateway.tools.gateway_id
  target_configuration {
    mcp {
      open_api_schema {
        inline_payload {
          payload = file(var.carrier_openapi_path)
        }
      }
    }
  }
  credential_provider_configuration {
    api_key {
      provider_arn              = aws_bedrockagentcore_api_key_credential_provider.carrier.credential_provider_arn
      credential_location       = "HEADER"
      credential_parameter_name = "x-api-key"
    }
  }
}

# --- Mémoire : court terme + stratégies long terme, conservation 30 jours (RGPD) ------------------------
resource "aws_bedrockagentcore_memory" "this" {
  name                  = replace("${var.name}_memory", "-", "_")
  event_expiry_duration = 30
  encryption_key_arn    = var.kms_key_arn
  tags                  = var.tags
}
resource "aws_bedrockagentcore_memory_strategy" "strategies" {
  for_each   = { summary = "SUMMARIZATION", preferences = "USER_PREFERENCE", semantic = "SEMANTIC" }
  name       = each.key
  memory_id  = aws_bedrockagentcore_memory.this.id
  type       = each.value
  namespaces = ["/customers/{actorId}/${each.key}"]
}

# --- Interpréteur de code pour l'agent Analyste : mode Sandbox, sans réseau -----------------------------
resource "aws_bedrockagentcore_code_interpreter" "analyst" {
  name = replace("${var.name}_analyst", "-", "_")
  network_configuration { network_mode = "SANDBOX" }
  tags = var.tags
}

output "runtime_arns" { value = { for k, r in aws_bedrockagentcore_agent_runtime.this : k => r.agent_runtime_arn } }
output "gateway_url" { value = aws_bedrockagentcore_gateway.tools.gateway_url }
output "gateway_arn" { value = aws_bedrockagentcore_gateway.tools.gateway_arn }
output "gateway_id" { value = aws_bedrockagentcore_gateway.tools.gateway_id }
output "memory_id" { value = aws_bedrockagentcore_memory.this.id }
output "code_interpreter_id" { value = aws_bedrockagentcore_code_interpreter.analyst.code_interpreter_id }
output "cognito_user_pool_id" { value = aws_cognito_user_pool.customers.id }
output "cognito_client_id" { value = aws_cognito_user_pool_client.console.id }
