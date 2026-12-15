# Environnement multi-cloud (module 10.4) : chaque agent sur son cloud, fédération d'identité sans clé.
# AWS : Console, API, orchestrateur, agent Commandes, serveur MCP · Azure : agent Remboursement ·
# Google Cloud : agents Connaissance et Analyste.

provider "aws" { region = var.aws_region }
provider "azurerm" {
  features {}
  subscription_id = var.azure_subscription_id
}
provider "azapi" {}
provider "azuread" {}
provider "google" {
  project = var.gcp_project
  region  = var.gcp_region
}
provider "google-beta" {
  project = var.gcp_project
  region  = var.gcp_region
}

variable "aws_region" {
  type    = string
  default = "eu-central-1"
}
variable "azure_subscription_id" { type = string }
variable "gcp_project" { type = string }
variable "gcp_region" {
  type    = string
  default = "europe-west1"
}
variable "orchestrator_role_name" {
  description = "Rôle d'exécution du runtime orchestrator sur AgentCore (créé par l'environnement aws)"
  type        = string
  default     = "shopassist-dev-orchestrator-runtime"
}
variable "azure_foundry_project_id" {
  description = "ID du projet Foundry de l'agent Remboursement (sortie foundry_project_id de l'environnement azure)"
  type        = string
  default     = ""
}
variable "gcp_wif_pool_id" {
  description = "Pool Workload Identity Federation. Un pool supprimé reste réservé 30 jours : make mc-apply le restaure"
  type        = string
  default     = "aws-shopassist"
}

data "aws_caller_identity" "me" {}
data "azuread_client_config" "me" {}
data "google_project" "this" { project_id = var.gcp_project }

# Les composants de chaque cloud réutilisent les environnements des modules 5, 7 et 9, appelés ici
# avec des variables qui n'activent que le nécessaire (cf. README de ce dossier).

# --- AWS : fédération d'identité sortante (jetons JWT signés par AWS) --------------------------------
resource "terraform_data" "aws_outbound_federation" {
  provisioner "local-exec" {
    command = "aws iam enable-outbound-web-identity-federation || true"
  }
}
data "external" "aws_issuer" {
  program    = ["sh", "-c", "aws iam get-outbound-web-identity-federation-info --query '{issuer: IssuerIdentifier}' --output json"]
  depends_on = [terraform_data.aws_outbound_federation]
}
resource "aws_iam_role_policy" "orchestrator_mints_tokens" {
  role = var.orchestrator_role_name
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Action = "sts:GetWebIdentityToken", Resource = "*" }] })
}

# --- Azure : l'orchestrateur AWS est reconnu par Entra grâce à un identifiant fédéré -------------------
resource "azuread_application" "orchestrator" {
  display_name = "shopassist-orchestrator"
}
resource "azuread_service_principal" "orchestrator" {
  client_id = azuread_application.orchestrator.client_id
}
resource "azuread_application_federated_identity_credential" "aws" {
  application_id = azuread_application.orchestrator.id
  display_name   = "aws-orchestrator"
  issuer         = data.external.aws_issuer.result.issuer
  subject        = "arn:aws:iam::${data.aws_caller_identity.me.account_id}:role/${var.orchestrator_role_name}"
  audiences      = ["api://AzureADTokenExchange"]
}

# --- Google Cloud : pool Workload Identity Federation avec un fournisseur AWS ---------------------------
resource "google_iam_workload_identity_pool" "aws" {
  workload_identity_pool_id = var.gcp_wif_pool_id
  display_name              = "AWS ShopAssist"
}
# Fournisseur OIDC : Google vérifie la signature du jeton AWS (outbound identity federation) avec les clés publiées
# par l'émetteur du compte. Le sujet du jeton est l'ARN du rôle (arn:aws:iam::<compte>:role/<nom>).
resource "google_iam_workload_identity_pool_provider" "aws" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.aws.workload_identity_pool_id
  workload_identity_pool_provider_id = "aws-oidc" # type OIDC (un fournisseur ne change pas de type)
  oidc { issuer_uri = data.external.aws_issuer.result.issuer }
  attribute_mapping = {
    "google.subject"     = "assertion.sub"
    "attribute.aws_role" = "assertion.sub.extract('role/{role}')"
  }
  attribute_condition = "attribute.aws_role == '${var.orchestrator_role_name}'"
}
resource "google_project_iam_member" "orchestrator_invokes_agents" {
  project = var.gcp_project
  role    = "roles/aiplatform.user"
  member  = "principalSet://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.aws.workload_identity_pool_id}/attribute.aws_role/${var.orchestrator_role_name}"
}

# L'application de l'orchestrateur peut appeler les agents du projet Foundry (rôle retiré par make mc-chaos).
resource "azurerm_role_assignment" "orchestrator_calls_refund" {
  count                = var.azure_foundry_project_id == "" ? 0 : 1
  scope                = var.azure_foundry_project_id
  role_definition_name = "Foundry User" # ex-« Azure AI User »
  principal_id         = azuread_service_principal.orchestrator.object_id
}

output "azure_tenant_id" { value = data.azuread_client_config.me.tenant_id }
output "azure_orchestrator_client_id" { value = azuread_application.orchestrator.client_id }
output "gcp_wif_provider" { value = google_iam_workload_identity_pool_provider.aws.name }
