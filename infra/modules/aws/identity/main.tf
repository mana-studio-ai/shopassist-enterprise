# Identité entrante (modules 4.6 et 5.1) : annuaire Cognito des clients, jetons JWT vérifiés par le runtime
# orchestrator et par la passerelle. Le claim customer_id est ajouté aux jetons par une Lambda de pré-génération.
# Les clients de test (sarah, karim, ops) sont créés par make aws-users-create : aucun mot de passe dans le state.
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.51" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
    random  = { source = "hashicorp/random", version = "~> 3.7" }
  }
}

variable "project" { type = string }
variable "kms_key_arn" { type = string }
variable "test_password" {
  description = "Mot de passe commun des clients de test (TEST_PASSWORD du .env)"
  type        = string
  sensitive   = true
}
variable "tags" {
  type    = map(string)
  default = {}
}

data "aws_region" "current" {}

# --- Lambda de pré-génération de jeton (V2) : custom:customer_id -> claim customer_id --------------------
data "archive_file" "token_claims" {
  type                    = "zip"
  output_path             = "${path.module}/.build/token_claims.zip"
  source_content_filename = "app.py"
  source_content          = <<-EOT
    def handler(event, context):
        customer = event["request"]["userAttributes"].get("custom:customer_id")
        if customer:
            claims = {"claimsToAddOrOverride": {"customer_id": customer}}
            event["response"]["claimsAndScopeOverrideDetails"] = {"accessTokenGeneration": claims,
                                                                  "idTokenGeneration": claims}
        return event
  EOT
}
resource "aws_iam_role" "token_claims" {
  name = "${var.project}-token-claims-role"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }] })
  tags = var.tags
}
resource "aws_iam_role_policy_attachment" "token_claims" {
  role       = aws_iam_role.token_claims.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}
resource "aws_lambda_function" "token_claims" {
  # checkov:skip=CKV_AWS_116:déclencheur Cognito synchrone, une file d'erreurs (DLQ) ne s'applique pas
  # checkov:skip=CKV_AWS_117:aucun accès réseau privé nécessaire (lit et modifie l'événement Cognito)
  # checkov:skip=CKV_AWS_173:aucune variable d'environnement
  # checkov:skip=CKV_AWS_272:code fourni par Terraform, signature de code non utilisée dans la formation
  # checkov:skip=CKV_AWS_115:appelée uniquement par Cognito, la concurrence suit le nombre de connexions
  function_name    = "${var.project}-token-claims"
  role             = aws_iam_role.token_claims.arn
  runtime          = "python3.12"
  handler          = "app.handler"
  filename         = data.archive_file.token_claims.output_path
  source_code_hash = data.archive_file.token_claims.output_base64sha256
  timeout          = 5
  tracing_config { mode = "Active" }
  tags = var.tags
}
resource "aws_lambda_permission" "cognito" {
  statement_id  = "cognito-pre-token"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.token_claims.function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.customers.arn
}

# --- Annuaire et clients ------------------------------------------------------------------------------
resource "aws_cognito_user_pool" "customers" {
  name                = "${var.project}-customers"
  user_pool_tier      = "ESSENTIALS" # nécessaire pour personnaliser le jeton d'accès (claim customer_id)
  deletion_protection = "INACTIVE"   # environnement de formation, détruit à la fin du module
  password_policy {
    minimum_length    = 12
    require_lowercase = true
    require_uppercase = true
    require_numbers   = true
    require_symbols   = true
  }
  schema {
    name                     = "customer_id"
    attribute_data_type      = "String"
    mutable                  = true
    developer_only_attribute = false
    string_attribute_constraints {
      min_length = 1
      max_length = 32
    }
  }
  lambda_config {
    pre_token_generation_config {
      lambda_arn     = aws_lambda_function.token_claims.arn
      lambda_version = "V2_0"
    }
  }
  tags = var.tags
}
resource "random_string" "domain" {
  length  = 6
  special = false
  upper   = false
}
resource "aws_cognito_user_pool_domain" "this" {
  domain       = "${var.project}-${random_string.domain.result}"
  user_pool_id = aws_cognito_user_pool.customers.id
}
resource "aws_cognito_resource_server" "gateway" {
  identifier   = "${var.project}-gateway"
  name         = "Passerelle outils ShopAssist"
  user_pool_id = aws_cognito_user_pool.customers.id
  scope {
    scope_name        = "tools"
    scope_description = "Appel des outils"
  }
}
resource "aws_cognito_user_pool_client" "console" {
  name                = "console"
  user_pool_id        = aws_cognito_user_pool.customers.id
  explicit_auth_flows = ["ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_PASSWORD_AUTH"]
}
resource "aws_cognito_user_pool_client" "agents" {
  name                                 = "agents"
  user_pool_id                         = aws_cognito_user_pool.customers.id
  generate_secret                      = true
  allowed_oauth_flows                  = ["client_credentials"]
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_scopes                 = ["${aws_cognito_resource_server.gateway.identifier}/tools"]
}

# Secret du client « agents », lu par l'agent Commandes (jeton de service vers la passerelle)
resource "aws_secretsmanager_secret" "agents" {
  # checkov:skip=CKV2_AWS_57:secret régénéré par Cognito à chaque création du client, rotation non pertinente ici
  name                    = "${var.project}/gateway-agents-client"
  kms_key_id              = var.kms_key_arn
  recovery_window_in_days = 0 # environnement de formation : suppression immédiate au destroy
  tags                    = var.tags
}
resource "aws_secretsmanager_secret_version" "agents" {
  secret_id = aws_secretsmanager_secret.agents.id
  secret_string = jsonencode({
    client_id     = aws_cognito_user_pool_client.agents.id
    client_secret = aws_cognito_user_pool_client.agents.client_secret
    scope         = "${aws_cognito_resource_server.gateway.identifier}/tools"
    token_url     = "https://${aws_cognito_user_pool_domain.this.domain}.auth.${data.aws_region.current.region}.amazoncognito.com/oauth2/token"
  })
}

# Clients de test de la recette (module 5.1) : personnages fictifs, identifiant client recopié dans le jeton
# (claim customer_id) par la Lambda token_claims. Le mot de passe est permanent (pas de changement forcé).
locals {
  test_users = {
    sarah = { customer_id = "C001", name = "Sarah Martin" }
    karim = { customer_id = "C002", name = "Karim Benali" }
    ops   = { customer_id = "OPS", name = "Opérateur ShopAssist" }
  }
}
resource "aws_cognito_user" "test" {
  for_each       = local.test_users
  user_pool_id   = aws_cognito_user_pool.customers.id
  username       = each.key
  password       = var.test_password
  message_action = "SUPPRESS"
  # customer_id : le provider ajoute le préfixe custom: des attributs personnalisés
  attributes = { name = each.value.name, customer_id = each.value.customer_id }
}

output "user_pool_id" { value = aws_cognito_user_pool.customers.id }
output "discovery_url" {
  value = "https://cognito-idp.${data.aws_region.current.region}.amazonaws.com/${aws_cognito_user_pool.customers.id}/.well-known/openid-configuration"
}
output "console_client_id" { value = aws_cognito_user_pool_client.console.id }
output "agents_client_id" { value = aws_cognito_user_pool_client.agents.id }
output "domain" { value = aws_cognito_user_pool_domain.this.domain }
output "agents_secret_name" { value = aws_secretsmanager_secret.agents.name }
output "agents_secret_arn" { value = aws_secretsmanager_secret.agents.arn }
