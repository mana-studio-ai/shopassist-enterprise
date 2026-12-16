# Garde-fous de plateforme (module 17.3) : ce que l'organisation impose à tous les projets, quel que soit le code.
#   AWS          : garde-fou de région (même JSON qu'une SCP) sur le rôle de l'équipe projet
#   Azure        : Azure Policy « Allowed locations » (refus) et « clés d'accès désactivées » (audit)
#   Google Cloud : politiques d'organisation gcp.resourceLocations et iam.disableServiceAccountKeyCreation
# À appliquer après les environnements applicatifs, à détruire en premier (make teardown-all).

provider "aws" {
  region  = "eu-central-1"
  profile = var.aws_profile
}
provider "azurerm" {
  features {}
}
provider "google" {
  project               = var.gcp_project
  billing_project       = var.gcp_project
  user_project_override = true
}

variable "aws_profile" {
  type    = string
  default = "formation"
}
variable "gcp_project" { type = string }
variable "azure_resource_group" {
  type    = string
  default = "rg-shopassist-dev"
}
variable "allowed_regions" {
  type        = map(list(string))
  description = "Régions autorisées par cloud : l'UE uniquement"
  default = {
    aws   = ["eu-central-1", "eu-west-1", "eu-west-3", "eu-north-1", "eu-south-1"]
    azure = ["swedencentral", "westeurope", "northeurope", "francecentral", "germanywestcentral"]
  }
}

locals {
  # Services globaux (sans région) : exclus du refus, comme dans l'exemple de SCP d'AWS
  aws_global_services = ["iam:*", "sts:*", "organizations:*", "account:*", "support:*", "budgets:*", "ce:*",
    "cloudfront:*", "route53:*", "waf:*", "health:*", "trustedadvisor:*", "sso:*", "identitystore:*"]
  aws_region_guard = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "RefuserHorsUE"
      Effect    = "Deny"
      NotAction = local.aws_global_services
      Resource  = "*"
      Condition = { StringNotEquals = { "aws:RequestedRegion" = var.allowed_regions.aws } }
    }]
  })
}

# --- AWS ------------------------------------------------------------------------------------------------
# Dans une organisation AWS, ce document est une SCP attachée à l'unité d'organisation des projets
# (aws_organizations_policy). Un compte isolé, ou le compte de gestion, n'est pas soumis aux SCP :
# le même document s'applique ici au rôle que prend l'équipe projet.
data "aws_caller_identity" "me" {}

resource "aws_iam_role" "team" {
  name = "shopassist-equipe-projet"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.me.account_id}:root" }, Action = "sts:AssumeRole" }] })
  tags = { Project = "shopassist", ManagedBy = "terraform", Owner = "equipe-plateforme" }
}
resource "aws_iam_role_policy_attachment" "team_power_user" {
  role       = aws_iam_role.team.name
  policy_arn = "arn:aws:iam::aws:policy/PowerUserAccess"
}
resource "aws_iam_role_policy" "region_guard" {
  name   = "garde-fou-regions-ue"
  role   = aws_iam_role.team.id
  policy = local.aws_region_guard
}

# --- Azure ----------------------------------------------------------------------------------------------
data "azurerm_resource_group" "project" { name = var.azure_resource_group }
data "azurerm_policy_definition" "allowed_locations" { display_name = "Allowed locations" }
data "azurerm_policy_definition" "ai_no_keys" { display_name = "Azure AI Services resources should have key access disabled (disable local authentication)" }

resource "azurerm_resource_group_policy_assignment" "allowed_locations" {
  name                 = "regions-ue"
  display_name         = "ShopAssist : régions de l'UE uniquement"
  resource_group_id    = data.azurerm_resource_group.project.id
  policy_definition_id = data.azurerm_policy_definition.allowed_locations.id
  parameters           = jsonencode({ listOfAllowedLocations = { value = var.allowed_regions.azure } })
}
resource "azurerm_resource_group_policy_assignment" "ai_no_keys" {
  name                 = "ia-sans-cles"
  display_name         = "ShopAssist : services d'IA sans clé d'accès"
  resource_group_id    = data.azurerm_resource_group.project.id
  policy_definition_id = data.azurerm_policy_definition.ai_no_keys.id
  parameters           = jsonencode({ effect = { value = "Audit" } })
}

# --- Google Cloud ---------------------------------------------------------------------------------------
resource "google_project_service" "orgpolicy" {
  service            = "orgpolicy.googleapis.com"
  disable_on_destroy = false
}
resource "google_org_policy_policy" "locations" {
  name   = "projects/${var.gcp_project}/policies/gcp.resourceLocations"
  parent = "projects/${var.gcp_project}"
  spec {
    rules {
      values { allowed_values = ["in:eu-locations"] }
    }
  }
  depends_on = [google_project_service.orgpolicy]
}
resource "google_org_policy_policy" "no_sa_keys" {
  name   = "projects/${var.gcp_project}/policies/iam.disableServiceAccountKeyCreation"
  parent = "projects/${var.gcp_project}"
  spec {
    rules { enforce = "TRUE" }
  }
  depends_on = [google_project_service.orgpolicy]
}

output "aws_region_guard" { value = local.aws_region_guard }
