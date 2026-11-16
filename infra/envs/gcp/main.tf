# Environnement Google Cloud complet (module 9.6) : terraform init -backend-config=../../backend-gcp.hcl
terraform {
  required_version = ">= 1.11"
  required_providers {
    google      = { source = "hashicorp/google", version = "~> 7.10" }
    google-beta = { source = "hashicorp/google-beta", version = "~> 7.10" }
  }
  backend "gcs" { prefix = "envs/gcp" }
}
provider "google" {
  project = var.project
  region  = var.region
}
provider "google-beta" {
  project = var.project
  region  = var.region
}
variable "project" { type = string }
variable "region" {
  type    = string
  default = "europe-west1"
}
variable "alert_email" { type = string }
variable "image_tag" {
  type    = string
  default = "1.0.0"
}
variable "access_policy_id" {
  type    = string
  default = null
}
module "platform" {
  source           = "../../modules/gcp/platform"
  project          = var.project
  region           = var.region
  name             = "shopassist"
  docs_path        = "${path.root}/../../../docs/knowledge"
  api_image        = "${var.region}-docker.pkg.dev/${var.project}/shopassist/api:${var.image_tag}"
  alert_email      = var.alert_email
  access_policy_id = var.access_policy_id
  labels           = { project = "shopassist", managed-by = "terraform" }
}
output "api_url" { value = module.platform.api_url }
output "console_site" { value = module.platform.console_site }
output "agent_resources" { value = module.platform.agent_resources }
