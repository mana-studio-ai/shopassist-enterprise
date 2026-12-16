# Bedrock AgentCore (modules 4 et 5) : runtimes, passerelle d'outils et ses cibles, Policy (Cedar), mémoire,
# Code Interpreter et évaluation en ligne. Reproduit la version manuelle des modules 4 et 5 (make aws-*).
#
# Noms des runtimes : <projet>_<environnement>_<composant> (shopassist_dev_orders). Le code les retrouve par leur nom
# (agentcore://orders, AGENTCORE_TARGET=<environnement>) : aucun ARN dans la configuration des conteneurs.
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}

variable "project" { type = string }
variable "environment" { type = string }
variable "images" {
  type        = map(string)
  description = "Image ECR par runtime : orchestrator, orders, knowledge, refund, analyst, mcp_orders"
}
variable "repository_arns" { type = map(string) }
variable "kms_key_arn" { type = string }
variable "orchestrator_extra_env" {
  description = "Variables ajoutées à l'orchestrateur (module 10 : catalogue multi-cloud, écrites par make mc-wire)"
  type        = map(string)
  default     = {}
}
variable "model_main" { type = string }
variable "model_small" { type = string }
variable "guardrail_id" { type = string }
variable "guardrail_arn" { type = string }
variable "guardrail_version" { type = string }
variable "knowledge_base_id" { type = string }
variable "knowledge_base_arn" { type = string }
variable "discovery_url" { type = string }
variable "console_client_id" { type = string }
variable "agents_client_id" { type = string }
variable "agents_secret_arn" { type = string }
variable "agents_secret_name" { type = string }
variable "carrier_url" { type = string }
variable "carrier_api_key" {
  type      = string
  sensitive = true
}
variable "carrier_openapi_path" { type = string }
variable "cedar_dir" { type = string }
variable "policy_mode" {
  type    = string
  default = "ENFORCE"
  validation {
    condition     = contains(["ENFORCE", "LOG_ONLY"], var.policy_mode)
    error_message = "policy_mode : ENFORCE ou LOG_ONLY."
  }
}
variable "evaluation_sampling" {
  type    = number
  default = 20
}
variable "private_network" {
  type        = bool
  default     = false
  description = "Runtimes en mode VPC (sous-réseaux privés et endpoints d'interface, module 5.3)"
}
variable "subnet_ids" {
  type    = list(string)
  default = []
}
variable "security_group_ids" {
  type    = list(string)
  default = []
}
variable "owners" {
  type        = map(string)
  default     = {}
  description = "Propriétaire de chaque agent (config/governance.yaml)"
}
variable "tags" {
  type    = map(string)
  default = {}
}

data "aws_region" "current" {}
data "aws_caller_identity" "me" {}

locals {
  region  = data.aws_region.current.region
  account = data.aws_caller_identity.me.account_id
  prefix  = "${var.project}_${var.environment}"
  arn     = "arn:aws:bedrock-agentcore:${local.region}:${local.account}"

  customer_header = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Customer-Id"
  user_header     = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Token"
  protocols = { orchestrator = "HTTP", orders = "A2A", knowledge = "A2A", refund = "A2A", analyst = "A2A",
  mcp_orders = "MCP" }
  ports = { orchestrator = "8080", orders = "9000", knowledge = "9000", refund = "9000", analyst = "9000",
  mcp_orders = "8000" }
  allowlists = {
    orchestrator = ["Authorization"] # le conteneur lit le claim customer_id du jeton (module 5.1)
    orders       = [local.customer_header, local.user_header]
    knowledge    = [local.customer_header]
    refund       = [local.customer_header]
    analyst      = [local.customer_header]
    mcp_orders   = [local.customer_header]
  }

  models = { LLM_PROVIDER = "bedrock", BEDROCK_MODEL_MAIN = var.model_main, BEDROCK_MODEL_SMALL = var.model_small }
  guard  = { GUARDRAIL_ID = var.guardrail_id, GUARDRAIL_VERSION = var.guardrail_version }
  common = { CLOUD = "aws", AWS_REGION = local.region, AGENTCORE_TARGET = var.environment }
  # Module 5.4 : traces OpenTelemetry (ADOT) vers CloudWatch, pour l'orchestrateur et les quatre agents
  otel = { AGENT_OBSERVABILITY_ENABLED = "true", OTEL_PYTHON_DISTRO = "aws_distro",
  OTEL_PYTHON_CONFIGURATOR = "aws_configurator", OTEL_EXPORTER_OTLP_PROTOCOL = "http/protobuf" }
  environment = {
    orchestrator = merge(local.common, local.models, local.guard, {
      AGENTS_CATALOG = "/src/config/agents.aws.yaml", PRICES_FILE = "/src/config/prices.yaml",
    AGENTCORE_MEMORY_ID = aws_bedrockagentcore_memory.this.id }, local.otel, var.orchestrator_extra_env)
    orders = merge(local.common, local.models, local.guard, {
      STRICT_IDENTITY = "true", TOOLS_GATEWAY_URL = "agentcore-gateway://${aws_bedrockagentcore_gateway.tools.name}",
    GATEWAY_CLIENT_SECRET_NAME = var.agents_secret_name }, local.otel)
    knowledge = merge(local.common, local.models, local.guard, {
    KNOWLEDGE_BACKEND = "bedrock-kb", KNOWLEDGE_BASE_ID = var.knowledge_base_id }, local.otel)
    refund     = merge(local.common, local.models, local.guard, { STRICT_IDENTITY = "true", TOOLS_GATEWAY_URL = "agentcore://mcp_orders" }, local.otel)
    analyst    = merge(local.common, local.models, { CODE_INTERPRETER_ID = aws_bedrockagentcore_code_interpreter.analyst.code_interpreter_id }, local.otel)
    mcp_orders = merge(local.common, { STRICT_IDENTITY = "true", MCP_ALLOWED_HOSTS = "*" })
  }

  # Droits propres à chaque runtime, en plus du socle commun (images, journaux, traces, modèles, identité)
  model_resources = [
    "arn:aws:bedrock:*:${local.account}:inference-profile/${var.model_main}",
    "arn:aws:bedrock:*:${local.account}:inference-profile/${var.model_small}",
    "arn:aws:bedrock:*::foundation-model/amazon.nova-*",
  ]
  invoke_runtimes = { Effect = "Allow", Action = ["bedrock-agentcore:InvokeAgentRuntime", "bedrock-agentcore:GetAgentCard"],
  Resource = ["${local.arn}:runtime/${local.prefix}_*", "${local.arn}:runtime/${local.prefix}_*/runtime-endpoint/*"] }
  list_runtimes = { Effect = "Allow", Action = ["bedrock-agentcore:ListAgentRuntimes", "bedrock-agentcore:ListGateways"],
  Resource = "*" }
  guardrail = { Effect = "Allow", Action = ["bedrock:ApplyGuardrail"],
  Resource = [var.guardrail_arn, "arn:aws:bedrock:*:${local.account}:guardrail-profile/*"] }
  specific = {
    orchestrator = [local.invoke_runtimes, local.list_runtimes, local.guardrail,
      { Effect = "Allow", Action = ["bedrock-agentcore:CreateEvent", "bedrock-agentcore:RetrieveMemoryRecords",
        "bedrock-agentcore:ListMemoryRecords"],
    Resource = [aws_bedrockagentcore_memory.this.arn] }]
    orders = [local.invoke_runtimes, local.list_runtimes, local.guardrail,
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [var.agents_secret_arn] },
    { Effect = "Allow", Action = ["bedrock-agentcore:GetGateway"], Resource = [aws_bedrockagentcore_gateway.tools.gateway_arn] }]
    knowledge = [local.guardrail, { Effect = "Allow", Action = ["bedrock:Retrieve"], Resource = [var.knowledge_base_arn] }]
    refund    = [local.invoke_runtimes, local.list_runtimes, local.guardrail]
    analyst = [{ Effect = "Allow", Action = ["bedrock-agentcore:StartCodeInterpreterSession",
      "bedrock-agentcore:InvokeCodeInterpreter", "bedrock-agentcore:StopCodeInterpreterSession"],
    Resource = [aws_bedrockagentcore_code_interpreter.analyst.code_interpreter_arn] }]
    mcp_orders = []
  }
}

# --- Rôle d'exécution par runtime, au moindre privilège -----------------------------------------------
resource "aws_iam_role" "runtime" {
  for_each = var.images
  name     = "${var.project}-${var.environment}-${replace(each.key, "_", "-")}-runtime"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole",
    Condition = { StringEquals = { "aws:SourceAccount" = local.account },
  ArnLike = { "aws:SourceArn" = "${local.arn}:*" } } }] })
  tags = var.tags
}
resource "aws_iam_role_policy" "runtime" {
  for_each = var.images
  name     = "runtime"
  role     = aws_iam_role.runtime[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
      { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"], Resource = [var.repository_arns[each.key]] },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [var.kms_key_arn] },
      { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
      Resource = ["arn:aws:logs:${local.region}:${local.account}:log-group:/aws/bedrock-agentcore/runtimes/*"] },
      { Effect = "Allow", Action = ["logs:DescribeLogGroups"], Resource = "*" },
      { Effect = "Allow", Action = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules",
      "xray:GetSamplingTargets"], Resource = "*" },
      { Effect = "Allow", Action = ["cloudwatch:PutMetricData"], Resource = "*",
      Condition = { StringEquals = { "cloudwatch:namespace" = "bedrock-agentcore" } } },
      { Effect = "Allow", Action = ["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
        "bedrock-agentcore:GetWorkloadAccessTokenForUserId"],
      Resource = ["${local.arn}:workload-identity-directory/default", "${local.arn}:workload-identity-directory/default/workload-identity/*"] },
      { Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:CountTokens"],
      Resource = local.model_resources },
    ], local.specific[each.key])
  })
}

# --- Runtimes : un par composant, protocole HTTP, A2A ou MCP ------------------------------------------
resource "aws_bedrockagentcore_agent_runtime" "this" {
  for_each           = var.images
  agent_runtime_name = "${local.prefix}_${each.key}"
  description        = "ShopAssist ${each.key} (${local.protocols[each.key]})"
  role_arn           = aws_iam_role.runtime[each.key].arn
  agent_runtime_artifact {
    container_configuration { container_uri = each.value }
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
  protocol_configuration { server_protocol = local.protocols[each.key] }
  environment_variables = merge(local.environment[each.key], { PORT = local.ports[each.key] })
  request_header_configuration { request_header_allowlist = local.allowlists[each.key] }
  # Entrée JWT (module 5.1) : l'orchestrateur n'accepte que les jetons de l'annuaire des clients
  dynamic "authorizer_configuration" {
    for_each = each.key == "orchestrator" ? [1] : []
    content {
      custom_jwt_authorizer {
        discovery_url   = var.discovery_url
        allowed_clients = [var.console_client_id, var.agents_client_id]
      }
    }
  }
  # Gouvernance (module 17) : propriétaire et nom d'agent tirés de config/governance.yaml
  tags       = merge(var.tags, { Agent = each.key, Owner = lookup(var.owners, each.key, "non-declare") })
  depends_on = [aws_iam_role_policy.runtime]
}

# --- Passerelle d'outils : serveur MCP Commandes et API transporteur ----------------------------------
resource "aws_iam_role" "gateway" {
  name = "${var.project}-${var.environment}-gateway"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole",
  Condition = { StringEquals = { "aws:SourceAccount" = local.account } } }] })
  tags = var.tags
}
resource "aws_iam_role_policy" "gateway" {
  name = "gateway"
  role = aws_iam_role.gateway.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["bedrock-agentcore:InvokeAgentRuntime"],
    Resource = ["${local.arn}:runtime/${local.prefix}_mcp_orders*"] },
    # Policy (module 5.2) : sans ces droits, la passerelle refuse tous les appels d'outils
    { Effect = "Allow", Action = ["bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions",
      "bedrock-agentcore:GetPolicyEngine"],
    Resource = [aws_bedrockagentcore_policy_engine.this.policy_engine_arn, "${local.arn}:gateway/*"] },
    { Effect = "Allow", Action = ["bedrock-agentcore:GetResourceApiKey", "bedrock-agentcore:GetWorkloadAccessToken"],
      Resource = ["${local.arn}:token-vault/default", "${local.arn}:token-vault/default/*",
    "${local.arn}:workload-identity-directory/default", "${local.arn}:workload-identity-directory/default/*"] },
    { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = "arn:aws:secretsmanager:${local.region}:${local.account}:secret:bedrock-agentcore-identity!*" },
  ] })
}
resource "aws_bedrockagentcore_gateway" "tools" {
  name            = "${var.project}-${var.environment}-gateway"
  description     = "Outils ShopAssist : serveur MCP Commandes et API transporteur"
  role_arn        = aws_iam_role.gateway.arn
  protocol_type   = "MCP"
  authorizer_type = "CUSTOM_JWT"
  authorizer_configuration {
    custom_jwt_authorizer {
      discovery_url   = var.discovery_url
      allowed_clients = [var.console_client_id, var.agents_client_id]
    }
  }
  protocol_configuration {
    mcp { search_type = "SEMANTIC" }
  }
  policy_engine_configuration {
    arn  = aws_bedrockagentcore_policy_engine.this.policy_engine_arn
    mode = var.policy_mode
  }
  tags       = var.tags
  depends_on = [aws_iam_role_policy.gateway]
}
resource "aws_bedrockagentcore_gateway_target" "orders" {
  name               = "orders-tools"
  description        = "Serveur MCP Commandes (runtime mcp_orders)"
  gateway_identifier = aws_bedrockagentcore_gateway.tools.gateway_id
  target_configuration {
    mcp {
      mcp_server {
        endpoint = "https://bedrock-agentcore.${local.region}.amazonaws.com/runtimes/${urlencode(aws_bedrockagentcore_agent_runtime.this["mcp_orders"].agent_runtime_arn)}/invocations?qualifier=DEFAULT"
      }
    }
  }
  credential_provider_configuration {
    gateway_iam_role {
      service = "bedrock-agentcore"
      region  = local.region
    }
  }
  # Identité du client transmise au serveur MCP (mode strict)
  metadata_configuration { allowed_request_headers = [local.customer_header] }
}
resource "aws_bedrockagentcore_api_key_credential_provider" "carrier" {
  name    = "${var.project}-${var.environment}-carrier-api-key"
  api_key = var.carrier_api_key
}
resource "aws_bedrockagentcore_gateway_target" "carrier" {
  name               = "carrier-api"
  description        = "API du transporteur (OpenAPI)"
  gateway_identifier = aws_bedrockagentcore_gateway.tools.gateway_id
  target_configuration {
    mcp {
      open_api_schema {
        inline_payload {
          payload = replace(file(var.carrier_openapi_path), "/servers: \\[\\{ url: \"[^\"]+\" \\}\\]/", "servers: [{ url: \"${var.carrier_url}\" }]")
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

# --- Policy (module 5.2) : moteur Cedar attaché à la passerelle, une politique par outil ---------------
resource "aws_bedrockagentcore_policy_engine" "this" {
  name        = "${local.prefix}_policies"
  description = "Politiques Cedar des outils ShopAssist"
  tags        = var.tags
}
resource "aws_bedrockagentcore_policy" "tools" {
  for_each         = fileset(var.cedar_dir, "*.cedar")
  name             = "${var.environment}_${trimsuffix(each.value, ".cedar")}" # noms uniques dans le compte
  description      = "Politique ShopAssist (agentcore/policies/cedar/${each.value})"
  policy_engine_id = aws_bedrockagentcore_policy_engine.this.policy_engine_id
  validation_mode  = "FAIL_ON_ANY_FINDINGS"
  definition {
    cedar {
      statement = replace(file("${var.cedar_dir}/${each.value}"), "{{GATEWAY_ARN}}", aws_bedrockagentcore_gateway.tools.gateway_arn)
    }
  }
  # Cedar ne connaît les actions « <cible>___<outil> » qu'une fois les cibles de la passerelle créées (READY, outils
  # synchronisés : le provider attend cet état). Sans cela : « unrecognized action » et CREATE_FAILED.
  depends_on = [aws_bedrockagentcore_gateway_target.orders, aws_bedrockagentcore_gateway_target.carrier]
}

# --- Mémoire : court terme + stratégies long terme, conservation 30 jours (RGPD) ------------------------
resource "aws_bedrockagentcore_memory" "this" {
  name                  = "${local.prefix}_memory"
  event_expiry_duration = 30
  encryption_key_arn    = var.kms_key_arn
  tags                  = var.tags
}
resource "aws_bedrockagentcore_memory_strategy" "strategies" {
  for_each = {
    summary     = { type = "SUMMARIZATION", namespace = "/customers/{actorId}/sessions/{sessionId}" }
    preferences = { type = "USER_PREFERENCE", namespace = "/customers/{actorId}/preferences" }
    semantic    = { type = "SEMANTIC", namespace = "/customers/{actorId}/facts" }
  }
  name                = each.key
  memory_id           = aws_bedrockagentcore_memory.this.id
  type                = each.value.type
  namespace_templates = [each.value.namespace]
}

# --- Interpréteur de code pour l'agent Analyste : mode Sandbox, sans réseau -----------------------------
resource "aws_bedrockagentcore_code_interpreter" "analyst" {
  name = "${local.prefix}_analyst"
  network_configuration { network_mode = "SANDBOX" }
  tags = var.tags
}

# --- Évaluation en ligne de l'orchestrateur (module 5.5) -------------------------------------------------
resource "aws_iam_role" "evaluation" {
  name = "${var.project}-${var.environment}-evaluation"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole",
    Condition = { StringEquals = { "aws:SourceAccount" = local.account, "aws:ResourceAccount" = local.account },
  ArnLike = { "aws:SourceArn" = ["${local.arn}:evaluator/*", "${local.arn}:online-evaluation-config/*"] } } }] })
  tags = var.tags
}
resource "aws_iam_role_policy" "evaluation" {
  # checkov:skip=CKV_AWS_355:droits prescrits par AgentCore Evaluations (requêtes Logs Insights sur les groupes à évaluer)
  name = "evaluation"
  role = aws_iam_role.evaluation.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["logs:DescribeLogGroups", "logs:GetQueryResults", "logs:StartQuery"], Resource = "*" },
    { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
    Resource = "arn:aws:logs:${local.region}:${local.account}:log-group:/aws/bedrock-agentcore/evaluations/*" },
    { Effect = "Allow", Action = ["logs:DescribeIndexPolicies", "logs:PutIndexPolicy"],
    Resource = "arn:aws:logs:${local.region}:${local.account}:log-group:aws/spans*" },
    { Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
    Resource = ["arn:aws:bedrock:*::foundation-model/*", "arn:aws:bedrock:*:${local.account}:inference-profile/*"] },
  ] })
}
resource "aws_bedrockagentcore_online_evaluation_config" "orchestrator" {
  online_evaluation_config_name = "${local.prefix}_orchestrator_eval"
  description                   = "Qualité des réponses de l'orchestrateur ShopAssist"
  evaluation_execution_role_arn = aws_iam_role.evaluation.arn
  enable_on_create              = true
  rule {
    sampling_config { sampling_percentage = var.evaluation_sampling }
    session_config { session_timeout_minutes = 15 }
  }
  data_source_config {
    cloudwatch_logs {
      # Le groupe du runtime est créé par AgentCore avec le runtime ; aws/spans par Transaction Search (module 5.4)
      log_group_names = ["aws/spans", "/aws/bedrock-agentcore/runtimes/${aws_bedrockagentcore_agent_runtime.this["orchestrator"].agent_runtime_id}-DEFAULT"]
      service_names   = ["${local.prefix}_orchestrator.DEFAULT"]
    }
  }
  dynamic "evaluator" {
    for_each = ["Builtin.Helpfulness", "Builtin.Correctness", "Builtin.ToolSelectionAccuracy", "Builtin.Harmfulness"]
    content { evaluator_id = evaluator.value }
  }
  tags       = var.tags
  depends_on = [aws_iam_role_policy.evaluation]
}

output "runtime_arns" { value = { for k, r in aws_bedrockagentcore_agent_runtime.this : k => r.agent_runtime_arn } }
output "orchestrator_arn" { value = aws_bedrockagentcore_agent_runtime.this["orchestrator"].agent_runtime_arn }
output "gateway_url" { value = aws_bedrockagentcore_gateway.tools.gateway_url }
output "gateway_id" { value = aws_bedrockagentcore_gateway.tools.gateway_id }
output "gateway_arn" { value = aws_bedrockagentcore_gateway.tools.gateway_arn }
output "gateway_name" { value = aws_bedrockagentcore_gateway.tools.name }
output "gateway_role_name" { value = aws_iam_role.gateway.name }
output "policy_engine_id" { value = aws_bedrockagentcore_policy_engine.this.policy_engine_id }
output "memory_id" { value = aws_bedrockagentcore_memory.this.id }
output "code_interpreter_id" { value = aws_bedrockagentcore_code_interpreter.analyst.code_interpreter_id }
output "evaluation_config_id" { value = aws_bedrockagentcore_online_evaluation_config.orchestrator.online_evaluation_config_id }
