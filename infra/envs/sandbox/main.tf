# Bac à sable du module 3.4 : un simple bucket pour apprendre à lire un plan.
terraform {
  required_version = ">= 1.11"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 7.10" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  backend "gcs" { prefix = "envs/sandbox" }
}

provider "google" {
  project = var.project
  region  = var.location
}

variable "project" { type = string }
variable "location" {
  type    = string
  default = "europe-west1"
}
variable "labels" {
  type    = map(string)
  default = { env = "sandbox" }
}
variable "versioning" {
  type        = bool
  description = "Versioning du bucket (Checkov CKV_GCP_78 le réclame)"
  default     = true
}

resource "random_id" "suffix" { byte_length = 3 }

resource "google_storage_bucket" "sandbox" {
  # checkov:skip=CKV_GCP_62:bac à sable éphémère sans données ; un bucket de journaux d'accès doublerait le plan du module 3.4
  name                        = "shopassist-sandbox-${random_id.suffix.hex}"
  location                    = var.location
  labels                      = merge(var.labels, { project = "shopassist" })
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  versioning { enabled = var.versioning }
}

output "bucket" { value = google_storage_bucket.sandbox.name }
