# Environnement AWS complet (module 5.6) : la version manuelle des modules 4 et 5, en Terraform.
#   terraform init -backend-config=../../backend-aws.hcl
#   terraform apply -target=module.images   # 1. dépôts ECR et projet CodeBuild
#   make aws-tf-images                      # 2. images arm64 construites dans CodeBuild
#   terraform plan -out=tfplan && terraform apply tfplan   # 3. tout le reste

provider "aws" {
  region = var.region
  default_tags { tags = local.tags }
}

locals {
  tags = { Project = var.project, Environment = var.environment, ManagedBy = "terraform" }
  name = "${var.project}-${var.environment}"
  # Registre des agents (module 17) : la fiche fournit le propriétaire, étiqueté sur chaque runtime
  owners = { for k, v in yamldecode(file("${path.module}/../../../config/governance.yaml")).agents : k => v.owner }
  components = {
    orchestrator = "core/orchestrator/Dockerfile"
    orders       = "agents/orders-strands/Dockerfile"
    knowledge    = "agents/knowledge-adk/Dockerfile"
    refund       = "agents/refund-maf/Dockerfile"
    analyst      = "agents/analyst/Dockerfile"
    mcp_orders   = "mcp-servers/orders/Dockerfile"
    api          = "api/Dockerfile"
  }
  # Défi final (module 18) : l'image de l'agent Fidélité est construite avec les autres ; ses runtimes sont créés
  # par le module loyalty_agent, seulement si enable_loyalty = true
  images   = merge(local.components, { loyalty = "challenge/loyalty-agent/Dockerfile" })
  runtimes = { for c, _ in local.components : c => "${module.images.registry}/${var.project}-${c}:${var.image_tag}" if c != "api" }
  # Module 15 : la préproduction reçoit une image avant la production ; la promotion déploie la même étiquette
  staging_tag      = coalesce(var.image_tag_staging, var.image_tag)
  staging_runtimes = { for c, _ in local.components : c => "${module.images.registry}/${var.project}-${c}:${local.staging_tag}" if c != "api" }
}

module "kms" {
  source = "../../modules/aws/kms"
  name   = local.name
}

module "images" {
  source      = "../../modules/aws/images"
  project     = var.project
  components  = local.images
  kms_key_arn = module.kms.key_arn
}

module "network" {
  source = "../../modules/aws/network"
  count  = var.private_network ? 1 : 0
  name   = local.name
}

module "guardrail" {
  source      = "../../modules/aws/guardrail"
  name        = "${local.name}-guardrail"
  pii_action  = var.pii_action
  kms_key_arn = module.kms.key_arn
}

module "knowledge_base" {
  source      = "../../modules/aws/knowledge_base"
  name        = local.name
  docs_path   = "${path.root}/../../../docs/knowledge"
  kms_key_arn = module.kms.key_arn
}

module "identity" {
  source        = "../../modules/aws/identity"
  project       = var.project
  kms_key_arn   = module.kms.key_arn
  test_password = var.test_password
}

module "carrier" {
  source      = "../../modules/aws/carrier_mock"
  project     = var.project
  kms_key_arn = module.kms.key_arn
}

module "agentcore" {
  source                 = "../../modules/aws/agentcore"
  owners                 = local.owners
  project                = var.project
  environment            = var.environment
  images                 = local.runtimes
  repository_arns        = module.images.repository_arns
  kms_key_arn            = module.kms.key_arn
  model_main             = var.model_main
  model_small            = var.model_small
  guardrail_id           = module.guardrail.guardrail_id
  guardrail_arn          = module.guardrail.guardrail_arn
  guardrail_version      = module.guardrail.guardrail_version
  knowledge_base_id      = module.knowledge_base.knowledge_base_id
  knowledge_base_arn     = module.knowledge_base.knowledge_base_arn
  discovery_url          = module.identity.discovery_url
  console_client_id      = module.identity.console_client_id
  agents_client_id       = module.identity.agents_client_id
  agents_secret_arn      = module.identity.agents_secret_arn
  agents_secret_name     = module.identity.agents_secret_name
  carrier_url            = module.carrier.url
  carrier_api_key        = module.carrier.api_key
  carrier_openapi_path   = "${path.root}/../../../mcp-servers/carrier/openapi.yaml"
  cedar_dir              = "${path.root}/../../../agentcore/policies/cedar"
  policy_mode            = var.policy_mode
  evaluation_sampling    = var.evaluation_sampling
  private_network        = var.private_network
  subnet_ids             = var.private_network ? module.network[0].private_subnet_ids : []
  security_group_ids     = var.private_network ? [module.network[0].security_group_id] : []
  orchestrator_extra_env = var.orchestrator_extra_env
}

# --- Préproduction (module 15) : mêmes modules, mêmes fondations (réseau, identité, clés, base de connaissances),
# runtimes et API séparés. En entreprise, c'est un autre compte AWS avec le même code Terraform.
module "agentcore_staging" {
  source               = "../../modules/aws/agentcore"
  owners               = local.owners
  count                = var.staging ? 1 : 0
  project              = var.project
  environment          = "staging"
  images               = local.staging_runtimes
  repository_arns      = module.images.repository_arns
  kms_key_arn          = module.kms.key_arn
  model_main           = coalesce(var.model_main_staging, var.model_main)
  model_small          = var.model_small
  guardrail_id         = module.guardrail.guardrail_id
  guardrail_arn        = module.guardrail.guardrail_arn
  guardrail_version    = module.guardrail.guardrail_version
  knowledge_base_id    = module.knowledge_base.knowledge_base_id
  knowledge_base_arn   = module.knowledge_base.knowledge_base_arn
  discovery_url        = module.identity.discovery_url
  console_client_id    = module.identity.console_client_id
  agents_client_id     = module.identity.agents_client_id
  agents_secret_arn    = module.identity.agents_secret_arn
  agents_secret_name   = module.identity.agents_secret_name
  carrier_url          = module.carrier.url
  carrier_api_key      = module.carrier.api_key
  carrier_openapi_path = "${path.root}/../../../mcp-servers/carrier/openapi.yaml"
  cedar_dir            = "${path.root}/../../../agentcore/policies/cedar"
  policy_mode          = var.policy_mode
  evaluation_sampling  = var.evaluation_sampling
  private_network      = var.private_network
  subnet_ids           = var.private_network ? module.network[0].private_subnet_ids : []
  security_group_ids   = var.private_network ? [module.network[0].security_group_id] : []
}

module "api_staging" {
  source           = "../../modules/aws/api_ecs_express"
  count            = var.staging ? 1 : 0
  name             = "${local.name}-staging"
  image            = "${module.images.registry}/${var.project}-api:${local.staging_tag}"
  orchestrator_arn = module.agentcore_staging[0].orchestrator_arn
  environment = {
    CLOUD             = "aws"
    AWS_REGION        = var.region
    ORCHESTRATOR_URL  = "agentcore://orchestrator"
    AGENTCORE_TARGET  = "staging"
    ORCHESTRATOR_AUTH = "jwt"
    CORS_ORIGINS      = module.console.console_url
  }
}

module "console" {
  source = "../../modules/aws/console_cloudfront"
  name   = local.name
}

module "api" {
  source           = "../../modules/aws/api_ecs_express"
  name             = local.name
  image            = "${module.images.registry}/${var.project}-api:${var.image_tag}"
  orchestrator_arn = module.agentcore.orchestrator_arn
  # Canary (module 15.5) : une part des conversations de production va aux runtimes de la préproduction
  canary_orchestrator_arn = var.staging && var.canary_percent > 0 ? module.agentcore_staging[0].orchestrator_arn : ""
  environment = {
    CLOUD             = "aws"
    AWS_REGION        = var.region
    ORCHESTRATOR_URL  = "agentcore://orchestrator" # désigné par son nom, aucun ARN dans le conteneur
    AGENTCORE_TARGET  = var.environment
    CANARY_TARGET     = var.staging && var.canary_percent > 0 ? "staging" : ""
    CANARY_PERCENT    = tostring(var.canary_percent)
    ORCHESTRATOR_AUTH = "jwt" # l'API transmet le jeton Cognito du client (module 5.1)
    CORS_ORIGINS      = module.console.console_url
  }
}

# --- Défi final (module 18) : l'agent Fidélité, branché sur la passerelle et le moteur de politiques existants ---
module "loyalty" {
  source             = "../../modules/aws/loyalty_agent"
  count              = var.enable_loyalty ? 1 : 0
  project            = var.project
  environment        = var.environment
  owner              = local.owners["loyalty"]
  image_uri          = "${module.images.registry}/${var.project}-loyalty:${var.image_tag}"
  repository_arn     = module.images.repository_arns["loyalty"]
  kms_key_arn        = module.kms.key_arn
  gateway_id         = module.agentcore.gateway_id
  gateway_arn        = module.agentcore.gateway_arn
  gateway_name       = module.agentcore.gateway_name
  gateway_role_name  = module.agentcore.gateway_role_name
  policy_engine_id   = module.agentcore.policy_engine_id
  cedar_dir          = "${path.root}/../../../policies/cedar/loyalty"
  private_network    = var.private_network
  subnet_ids         = var.private_network ? module.network[0].private_subnet_ids : []
  security_group_ids = var.private_network ? [module.network[0].security_group_id] : []
}
