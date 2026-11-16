# Environnement multi-cloud (module 10.4) : chaque agent sur son cloud, fédération d'identité sans clé.
# AWS : Console, API, orchestrateur, agent Commandes, serveur MCP · Azure : agent Remboursement ·
# Google Cloud : agents Connaissance et Analyste.
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws         = { source = "hashicorp/aws", version = "~> 6.51" }
    azurerm     = { source = "hashicorp/azurerm", version = "~> 4.50" }
    azapi       = { source = "azure/azapi", version = "~> 2.7" }
    azuread     = { source = "hashicorp/azuread", version = "~> 3.6" }
    google      = { source = "hashicorp/google", version = "~> 7.10" }
    google-beta = { source = "hashicorp/google-beta", version = "~> 7.10" }
    external    = { source = "hashicorp/external", version = "~> 2.3" }
  }
  backend "s3" {
    key          = "envs/multicloud/terraform.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}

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
  type    = string
  default = "shopassist-multicloud-orchestrator-runtime"
}

data "aws_caller_identity" "me" {}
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
  program    = ["sh", "-c", "aws iam get-outbound-web-identity-federation-info --query '{issuer: IssuerUrl}' --output json"]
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
  workload_identity_pool_id = "aws-shopassist"
  display_name              = "AWS ShopAssist"
}
resource "google_iam_workload_identity_pool_provider" "aws" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.aws.workload_identity_pool_id
  workload_identity_pool_provider_id = "aws"
  aws { account_id = data.aws_caller_identity.me.account_id }
  attribute_mapping = {
    "google.subject"     = "assertion.arn"
    "attribute.aws_role" = "assertion.arn.extract('assumed-role/{role}/')"
  }
  attribute_condition = "attribute.aws_role == '${var.orchestrator_role_name}'"
}
resource "google_project_iam_member" "orchestrator_invokes_agents" {
  project = var.gcp_project
  role    = "roles/aiplatform.user"
  member  = "principalSet://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.aws.workload_identity_pool_id}/attribute.aws_role/${var.orchestrator_role_name}"
}

output "azure_orchestrator_client_id" { value = azuread_application.orchestrator.client_id }
output "gcp_wif_provider" { value = google_iam_workload_identity_pool_provider.aws.name }
