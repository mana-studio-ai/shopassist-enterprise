# Solution de référence du défi final (module 16) : agent Fidélité sur AgentCore Runtime (A2A),
# outil grant_gesture exposé par la passerelle et protégé par une politique Cedar (policies/cedar/loyalty.cedar).
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.51" }
  }
}

variable "name" {
  type    = string
  default = "shopassist"
}
variable "image_uri" { type = string }
variable "gateway_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "security_group_ids" { type = list(string) }
variable "owner" {
  type    = string
  default = "equipe-fidelite"
}

data "aws_region" "current" {}
data "aws_caller_identity" "current" {}

# Identité dédiée : lecture de l'image, journaux, et rien d'autre (pas de modèle : l'agent est déterministe)
resource "aws_iam_role" "loyalty" {
  name = "${var.name}-loyalty-runtime"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole",
  Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id } } }] })
  tags = { owner = var.owner, purpose = "Points de fidélité et gestes commerciaux plafonnés" }
}
resource "aws_iam_role_policy" "loyalty" {
  role = aws_iam_role.loyalty.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
    { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
    Resource = "arn:aws:ecr:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:repository/shopassist-loyalty" },
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
    Resource = "arn:aws:logs:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*" },
  ] })
}

resource "aws_bedrockagentcore_agent_runtime" "loyalty" {
  agent_runtime_name = "${var.name}_loyalty"
  role_arn           = aws_iam_role.loyalty.arn
  agent_runtime_artifact {
    container_configuration { container_uri = var.image_uri }
  }
  network_configuration {
    network_mode = "VPC"
    network_mode_config {
      subnets         = var.subnet_ids
      security_groups = var.security_group_ids
    }
  }
  protocol_configuration { server_protocol = "A2A" }
  environment_variables = { CLOUD = "aws", COMPONENT = "loyalty" }
  tags                  = { owner = var.owner, purpose = "Points de fidélité et gestes commerciaux plafonnés" }
}

# L'outil grant_gesture passe par la passerelle : c'est là que la politique Cedar s'applique
resource "aws_bedrockagentcore_gateway_target" "loyalty" {
  name               = "loyalty-tools"
  gateway_identifier = var.gateway_id
  target_configuration {
    mcp {
      mcp_server {
        endpoint = "https://bedrock-agentcore.${data.aws_region.current.region}.amazonaws.com/runtimes/${urlencode(aws_bedrockagentcore_agent_runtime.loyalty.agent_runtime_arn)}/invocations"
      }
    }
  }
  credential_provider_configuration {
    gateway_iam_role {}
  }
}

output "runtime_arn" { value = aws_bedrockagentcore_agent_runtime.loyalty.agent_runtime_arn }
output "cedar_policy" { value = file("${path.module}/../../../../policies/cedar/loyalty.cedar") }
