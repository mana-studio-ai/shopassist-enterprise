# Défi final (module 18) : agent Fidélité sur AgentCore Runtime, module réutilisable.
#   - runtime « loyalty » (A2A) : l'agent, appelé par l'orchestrateur ;
#   - runtime « mcp_loyalty » (MCP) : ses outils get_points et grant_gesture, même image (LOYALTY_MODE=mcp) ;
#   - cible « loyalty-tools » sur la passerelle existante, et la politique Cedar qui plafonne grant_gesture à 20 € ;
#   - une identité (rôle d'exécution) par runtime, au moindre privilège : aucun accès aux modèles.
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}

variable "project" { type = string }
variable "environment" { type = string }
variable "image_uri" { type = string }
variable "repository_arn" { type = string }
variable "kms_key_arn" { type = string }
variable "gateway_id" { type = string }
variable "gateway_arn" { type = string }
variable "gateway_name" { type = string }
variable "gateway_role_name" { type = string }
variable "policy_engine_id" { type = string }
variable "cedar_dir" { type = string }
variable "owner" {
  type    = string
  default = "equipe-fidelite"
}
variable "private_network" {
  type    = bool
  default = false
}
variable "subnet_ids" {
  type    = list(string)
  default = []
}
variable "security_group_ids" {
  type    = list(string)
  default = []
}
variable "tags" {
  type    = map(string)
  default = {}
}

data "aws_region" "current" {}
data "aws_caller_identity" "me" {}

locals {
  region          = data.aws_region.current.region
  account         = data.aws_caller_identity.me.account_id
  arn             = "arn:aws:bedrock-agentcore:${local.region}:${local.account}"
  prefix          = "${var.project}_${var.environment}"
  customer_header = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Customer-Id"
  user_header     = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Token"
  common          = { CLOUD = "aws", AWS_REGION = local.region, AGENTCORE_TARGET = var.environment }
  # Traces OpenTelemetry (ADOT) vers CloudWatch, comme les autres agents (module 5.4)
  otel = { AGENT_OBSERVABILITY_ENABLED = "true", OTEL_PYTHON_DISTRO = "aws_distro",
  OTEL_PYTHON_CONFIGURATOR = "aws_configurator", OTEL_EXPORTER_OTLP_PROTOCOL = "http/protobuf" }
  runtimes = {
    loyalty = { protocol = "A2A", port = "9000", headers = [local.customer_header, local.user_header],
    env = { LOYALTY_TOOLS_URL = "agentcore-gateway://${var.gateway_name}", TOOLS_GATEWAY_TARGET = "loyalty-tools" } }
    mcp_loyalty = { protocol = "MCP", port = "8000", headers = [local.customer_header],
    env = { LOYALTY_MODE = "mcp", MCP_ALLOWED_HOSTS = "*", STRICT_IDENTITY = "true" } }
  }
  tags = merge(var.tags, { Owner = var.owner, Agent = "loyalty" })
  # L'agent retrouve la passerelle par son nom ; le serveur d'outils n'a besoin que du socle
  specific = {
    loyalty = [{ Effect = "Allow", Action = ["bedrock-agentcore:ListGateways"], Resource = "*" },
    { Effect = "Allow", Action = ["bedrock-agentcore:GetGateway"], Resource = [var.gateway_arn] }]
    mcp_loyalty = []
  }
}

# --- Identité : un rôle par runtime. L'agent lit la passerelle ; le serveur d'outils, rien de plus que le socle ---
resource "aws_iam_role" "runtime" {
  for_each = local.runtimes
  name     = "${var.project}-${var.environment}-${replace(each.key, "_", "-")}-runtime"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole",
    Condition = { StringEquals = { "aws:SourceAccount" = local.account },
  ArnLike = { "aws:SourceArn" = "${local.arn}:*" } } }] })
  tags = local.tags
}
resource "aws_iam_role_policy" "runtime" {
  for_each = local.runtimes
  name     = "runtime"
  role     = aws_iam_role.runtime[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = concat([
    { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
    { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"], Resource = [var.repository_arn] },
    { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [var.kms_key_arn] },
    { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
    Resource = ["arn:aws:logs:${local.region}:${local.account}:log-group:/aws/bedrock-agentcore/runtimes/*"] },
    { Effect = "Allow", Action = ["logs:DescribeLogGroups"], Resource = "*" },
    { Effect = "Allow", Action = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules",
    "xray:GetSamplingTargets"], Resource = "*" },
  ], local.specific[each.key]) })
}

# --- Runtimes : l'agent (A2A) et ses outils (MCP), même image ------------------------------------------
resource "aws_bedrockagentcore_agent_runtime" "this" {
  for_each           = local.runtimes
  agent_runtime_name = "${local.prefix}_${each.key}"
  description        = "ShopAssist ${each.key} (${each.value.protocol}, défi final)"
  role_arn           = aws_iam_role.runtime[each.key].arn
  agent_runtime_artifact {
    container_configuration { container_uri = var.image_uri }
  }
  network_configuration {
    network_mode = var.private_network ? "VPC" : "PUBLIC"
    dynamic "network_mode_config" {
      for_each = var.private_network ? [1] : []
      content {
        subnets         = var.subnet_ids
        security_groups = var.security_group_ids
      }
    }
  }
  protocol_configuration { server_protocol = each.value.protocol }
  environment_variables = merge(local.common, local.otel, each.value.env, { PORT = each.value.port })
  request_header_configuration { request_header_allowlist = each.value.headers }
  tags       = local.tags
  depends_on = [aws_iam_role_policy.runtime]
}

# --- Passerelle : la cible loyalty-tools, que la passerelle a le droit d'appeler -------------------------
resource "aws_iam_role_policy" "gateway" {
  name = "loyalty-tools"
  role = var.gateway_role_name
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Action = ["bedrock-agentcore:InvokeAgentRuntime"],
  Resource = ["${aws_bedrockagentcore_agent_runtime.this["mcp_loyalty"].agent_runtime_arn}*"] }] })
}
resource "aws_bedrockagentcore_gateway_target" "loyalty" {
  name               = "loyalty-tools"
  description        = "Outils de l'agent Fidélité (runtime mcp_loyalty)"
  gateway_identifier = var.gateway_id
  target_configuration {
    mcp {
      mcp_server {
        endpoint = "https://bedrock-agentcore.${local.region}.amazonaws.com/runtimes/${urlencode(aws_bedrockagentcore_agent_runtime.this["mcp_loyalty"].agent_runtime_arn)}/invocations?qualifier=DEFAULT"
      }
    }
  }
  credential_provider_configuration {
    gateway_iam_role {
      service = "bedrock-agentcore"
      region  = local.region
    }
  }
  metadata_configuration { allowed_request_headers = [local.customer_header] }
  depends_on = [aws_iam_role_policy.gateway]
}

# --- Politique Cedar : le plafond de 20 € appliqué par la plateforme ------------------------------------
resource "aws_bedrockagentcore_policy" "loyalty" {
  for_each         = fileset(var.cedar_dir, "*.cedar") # get_points, grant_gesture : une politique par outil
  name             = "${var.environment}_loyalty_${trimsuffix(each.value, ".cedar")}"
  description      = "Agent Fidélité (policies/cedar/loyalty/${each.value})"
  policy_engine_id = var.policy_engine_id
  validation_mode  = "FAIL_ON_ANY_FINDINGS"
  definition {
    cedar {
      statement = replace(file("${var.cedar_dir}/${each.value}"), "{{GATEWAY_ARN}}", var.gateway_arn)
    }
  }
  # Cedar ne connaît les actions loyalty-tools___* qu'une fois la cible créée et ses outils synchronisés
  depends_on = [aws_bedrockagentcore_gateway_target.loyalty]
}

output "runtime_names" { value = [for r in aws_bedrockagentcore_agent_runtime.this : r.agent_runtime_name] }
output "policy_ids" { value = { for k, p in aws_bedrockagentcore_policy.loyalty : k => p.policy_id } }
