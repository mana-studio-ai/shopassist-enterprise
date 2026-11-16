# Environnement AWS complet (module 5.6) : terraform init -backend-config=../../backend-aws.hcl
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
  backend "s3" {
    key          = "envs/aws/terraform.tfstate"
    use_lockfile = true # verrou natif S3, sans DynamoDB
    encrypt      = true
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = local.tags }
}

locals {
  tags   = { Project = var.project, Environment = var.environment, ManagedBy = "terraform" }
  name   = "${var.project}-${var.environment}"
  ecr    = "${data.aws_caller_identity.me.account_id}.dkr.ecr.${var.region}.amazonaws.com"
  images = { for c in ["orchestrator", "orders", "knowledge", "refund", "analyst", "mcp-orders"] : c => "${local.ecr}/${var.project}-${c}:${var.image_tag}" }
  model_arns = [
    "arn:aws:bedrock:*:${data.aws_caller_identity.me.account_id}:inference-profile/${var.model_main}",
    "arn:aws:bedrock:*:${data.aws_caller_identity.me.account_id}:inference-profile/${var.model_small}",
    "arn:aws:bedrock:*::foundation-model/*",
  ]
}

data "aws_caller_identity" "me" {}

resource "aws_ecr_repository" "component" {
  for_each             = toset(concat(keys(local.images), ["api"]))
  name                 = "${var.project}-${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true
  image_scanning_configuration { scan_on_push = true }
}

module "network" {
  source = "../../modules/aws/network"
  name   = local.name
}

module "kms" {
  source = "../../modules/aws/kms"
  name   = local.name
}

module "guardrail" {
  source      = "../../modules/aws/guardrail"
  name        = "${var.project}-guardrail"
  pii_action  = var.pii_action
  kms_key_arn = module.kms.key_arn
}

module "knowledge_base" {
  source      = "../../modules/aws/knowledge_base"
  name        = local.name
  docs_path   = "${path.root}/../../../docs/knowledge"
  kms_key_arn = module.kms.key_arn
}

module "agentcore" {
  source               = "../../modules/aws/agentcore"
  name                 = local.name
  images               = local.images
  subnet_ids           = module.network.private_subnet_ids
  security_group_ids   = [module.network.security_group_id]
  kms_key_arn          = module.kms.key_arn
  model_arns           = local.model_arns
  guardrail_arn        = module.guardrail.guardrail_arn
  carrier_openapi_path = "${path.root}/../../../mcp-servers/carrier/openapi.yaml"
  environment = {
    LLM_PROVIDER        = "bedrock"
    BEDROCK_MODEL_MAIN  = var.model_main
    BEDROCK_MODEL_SMALL = var.model_small
    GUARDRAIL_ID        = module.guardrail.guardrail_id
    GUARDRAIL_VERSION   = module.guardrail.guardrail_version
    KNOWLEDGE_BACKEND   = "bedrock-kb"
    KNOWLEDGE_BASE_ID   = module.knowledge_base.knowledge_base_id
  }
}

module "api" {
  source = "../../modules/aws/api_ecs_express"
  name   = local.name
  image  = "${local.ecr}/${var.project}-api:${var.image_tag}"
  environment = {
    CLOUD                    = "aws"
    ORCHESTRATOR_RUNTIME_ARN = module.agentcore.runtime_arns["orchestrator"]
    CORS_ORIGINS             = "*"
  }
}

module "console" {
  source = "../../modules/aws/console_cloudfront"
  name   = local.name
}

module "observability" {
  source      = "../../modules/aws/observability"
  name        = local.name
  alert_email = var.alert_email
}

# Défi final (module 16) — décommenter après avoir poussé l'image shopassist-loyalty
# module "loyalty" {
#   source             = "../../modules/aws/loyalty_agent"
#   image_uri          = "${local.ecr}/${var.project}-loyalty:${var.image_tag}"
#   gateway_id         = module.agentcore.gateway_id
#   subnet_ids         = module.network.private_subnet_ids
#   security_group_ids = [module.network.security_group_id]
# }
