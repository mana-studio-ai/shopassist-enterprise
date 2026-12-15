# Confiance OIDC entre GitHub Actions et les trois clouds (module 14.1) : aucun secret dans GitHub.

provider "aws" { region = var.aws_region }
provider "azurerm" {
  features {}
  subscription_id = var.azure_subscription_id
}
provider "google" { project = var.gcp_project }

variable "repository" {
  type    = string
  default = "mana-studio-ai/shopassist-enterprise"
}
variable "aws_region" {
  type    = string
  default = "eu-central-1"
}
variable "azure_subscription_id" { type = string }
variable "gcp_project" { type = string }

# Seuls les jobs de ce dépôt qui tournent dans un environnement GitHub approuvé obtiennent des droits :
# la préproduction (staging) et la production. Une autre branche, un autre dépôt, un job sans environnement : refusés.
variable "environments" {
  type    = list(string)
  default = ["staging", "production"]
}
# Sujet du jeton GitHub au format à identifiants immuables : repo:<org>@<id>/<dépôt>@<id>:environment:<env>.
# Un dépôt supprimé puis recréé sous le même nom a un autre identifiant : il ne peut pas hériter de la confiance.
# Identifiants : gh api repos/<org>/<dépôt> --jq '"\(.owner.login)@\(.owner.id)/\(.name)@\(.id)"'
variable "repository_subject" {
  type    = string
  default = "mana-studio-ai@357542672/shopassist-enterprise@1460502750"
}
locals { subjects = [for e in var.environments : "repo:${var.repository_subject}:environment:${e}"] }

# --- AWS --------------------------------------------------------------------------------------------
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}
resource "aws_iam_role" "deploy" {
  name = "shopassist-github-deploy"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Federated = aws_iam_openid_connect_provider.github.arn }, Action = "sts:AssumeRoleWithWebIdentity",
    Condition = { StringEquals = { "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com",
  "token.actions.githubusercontent.com:sub" = local.subjects } } }] })
}
resource "aws_iam_role_policy_attachment" "deploy" {
  role       = aws_iam_role.deploy.name
  policy_arn = "arn:aws:iam::aws:policy/PowerUserAccess" # formation : à restreindre en entreprise
}

# PowerUserAccess exclut IAM : Terraform doit pourtant lire les rôles existants et les passer aux runtimes.
resource "aws_iam_role_policy" "deploy_iam" {
  name = "terraform-iam-read-pass"
  role = aws_iam_role.deploy.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["iam:Get*", "iam:List*"], Resource = "*" },
    { Effect = "Allow", Action = ["iam:PassRole", "iam:PutRolePolicy", "iam:UpdateAssumeRolePolicy"],
  Resource = "arn:aws:iam::*:role/shopassist-*" }] })
}

# --- Azure ------------------------------------------------------------------------------------------
resource "azuread_application" "deploy" { display_name = "shopassist-github-deploy" }
resource "azuread_service_principal" "deploy" { client_id = azuread_application.deploy.client_id }
resource "azuread_application_federated_identity_credential" "github" {
  for_each       = toset(var.environments)
  application_id = azuread_application.deploy.id
  display_name   = "github-${each.key}"
  issuer         = "https://token.actions.githubusercontent.com"
  subject        = "repo:${var.repository_subject}:environment:${each.key}"
  audiences      = ["api://AzureADTokenExchange"]
}
resource "azurerm_role_assignment" "deploy" {
  scope                = "/subscriptions/${var.azure_subscription_id}"
  role_definition_name = "Contributor"
  principal_id         = azuread_service_principal.deploy.object_id
}

# --- Google Cloud -----------------------------------------------------------------------------------
data "google_project" "this" { project_id = var.gcp_project }
resource "google_iam_workload_identity_pool" "github" { workload_identity_pool_id = "github" }
resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  oidc { issuer_uri = "https://token.actions.githubusercontent.com" }
  attribute_mapping = {
    "google.subject"        = "assertion.sub"
    "attribute.repository"  = "assertion.repository"
    "attribute.environment" = "assertion.environment"
  }
  attribute_condition = "assertion.repository == '${var.repository}' && assertion.environment in ${jsonencode(var.environments)}"
}
resource "google_service_account" "deploy" { account_id = "shopassist-github-deploy" }
resource "google_service_account_iam_member" "wif" {
  service_account_id = google_service_account.deploy.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/github/attribute.repository/${var.repository}"
}
resource "google_project_iam_member" "deploy" {
  project = var.gcp_project
  role    = "roles/editor"
  member  = "serviceAccount:${google_service_account.deploy.email}"
}

output "aws_role_arn" { value = aws_iam_role.deploy.arn }
output "azure_client_id" { value = azuread_application.deploy.client_id }
output "gcp_workload_identity_provider" { value = google_iam_workload_identity_pool_provider.github.name }
output "gcp_service_account" { value = google_service_account.deploy.email }
