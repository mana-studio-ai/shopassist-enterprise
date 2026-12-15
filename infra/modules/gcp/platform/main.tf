# Plateforme Google Cloud de ShopAssist (modules 8 et 9) : API, KMS, Model Armor, documents RAG, agents sur
# Agent Runtime, API Cloud Run, Console Firebase Hosting, périmètre VPC Service Controls, alertes.
terraform {
  required_version = ">= 1.11"
  required_providers {
    google      = { source = "hashicorp/google", version = "~> 7.10" }
    google-beta = { source = "hashicorp/google-beta", version = "~> 7.10" }
  }
}

variable "project" { type = string }
variable "region" {
  type    = string
  default = "europe-west1"
}
variable "name" { type = string }
variable "docs_path" { type = string }
variable "api_image" { type = string }
variable "agents" {
  type        = map(string)
  description = "Agents déployés sur Agent Runtime (nom → framework)"
  default     = { orchestrator = "langgraph", orders = "custom", knowledge = "google-adk", refund = "custom", analyst = "langgraph" }
}
variable "access_policy_id" {
  type        = string
  default     = null
  description = "Politique d'accès de l'organisation (VPC Service Controls) ; null pour ne pas créer de périmètre"
}
variable "alert_email" { type = string }
variable "labels" {
  type    = map(string)
  default = {}
}

data "google_project" "this" { project_id = var.project }

# --- API : sur Google Cloud, c'est souvent l'étape oubliée (vidéo 9.6) -----------------------------------
resource "google_project_service" "api" {
  for_each = toset(["aiplatform.googleapis.com", "modelarmor.googleapis.com", "run.googleapis.com",
    "cloudbuild.googleapis.com", "cloudkms.googleapis.com", "secretmanager.googleapis.com", "firebasehosting.googleapis.com",
  "accesscontextmanager.googleapis.com", "cloudtrace.googleapis.com", "monitoring.googleapis.com"])
  project            = var.project
  service            = each.key
  disable_on_destroy = false
}

# --- Chiffrement CMEK --------------------------------------------------------------------------------
resource "google_kms_key_ring" "this" {
  name     = var.name
  location = var.region
  project  = var.project
}
resource "google_kms_crypto_key" "this" {
  name            = "${var.name}-key"
  key_ring        = google_kms_key_ring.this.id
  rotation_period = "7776000s" # 90 jours
}

# --- Model Armor (module 8.3) ------------------------------------------------------------------------
resource "google_model_armor_template" "this" {
  project     = var.project
  location    = var.region
  template_id = "${var.name}-armor"
  filter_config {
    pi_and_jailbreak_filter_settings {
      filter_enforcement = "ENABLED"
      confidence_level   = "MEDIUM_AND_ABOVE"
    }
    malicious_uri_filter_settings { filter_enforcement = "ENABLED" }
    sdp_settings {
      basic_config { filter_enforcement = "ENABLED" }
    }
    rai_settings {
      dynamic "rai_filters" {
        for_each = ["HATE_SPEECH", "HARASSMENT", "SEXUALLY_EXPLICIT", "DANGEROUS"]
        content {
          filter_type      = rai_filters.value
          confidence_level = "MEDIUM_AND_ABOVE"
        }
      }
    }
  }
  depends_on = [google_project_service.api]
}

# --- Documents RAG (le corpus RAG Engine est créé par scripts/gcp/rag_corpus.py) ------------------------
resource "google_storage_bucket" "kb" {
  name                        = "${var.project}-${var.name}-kb"
  project                     = var.project
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = var.labels
  versioning { enabled = true }
  encryption { default_kms_key_name = google_kms_crypto_key.this.id }
  depends_on = [google_kms_crypto_key_iam_member.storage]
}
resource "google_kms_crypto_key_iam_member" "storage" {
  crypto_key_id = google_kms_crypto_key.this.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:service-${data.google_project.this.number}@gs-project-accounts.iam.gserviceaccount.com"
}
resource "google_storage_bucket_object" "doc" {
  for_each = fileset(var.docs_path, "*.md")
  bucket   = google_storage_bucket.kb.name
  name     = each.value
  source   = "${var.docs_path}/${each.value}"
}
resource "terraform_data" "rag_corpus" {
  triggers_replace = [google_storage_bucket.kb.name]
  provisioner "local-exec" {
    command = "python3 ${path.module}/../../../../scripts/gcp/rag_corpus.py --project ${var.project} --region ${var.region} --bucket ${google_storage_bucket.kb.name} --name ${var.name}-kb"
  }
  depends_on = [google_storage_bucket_object.doc]
}

# --- Identités : un compte de service par composant, droits précis (module 9.1) ------------------------
resource "google_service_account" "component" {
  for_each     = merge(var.agents, { api = "fastapi" })
  project      = var.project
  account_id   = "${var.name}-${each.key}"
  display_name = "ShopAssist ${each.key}"
}
resource "google_project_iam_member" "agents_use_models" {
  for_each = var.agents
  project  = var.project
  role     = "roles/aiplatform.user"
  member   = "serviceAccount:${google_service_account.component[each.key].email}"
}
resource "google_project_iam_member" "api_invokes_agents" {
  project = var.project
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.component["api"].email}"
}

# --- Agents sur Agent Runtime (ancien nom technique : reasoning engine, vidéo 9.6) ----------------------
# Le paquet de chaque agent est préparé dans un bucket de transit par scripts/gcp/stage_agents.py.
resource "google_storage_bucket" "staging" {
  name                        = "${var.project}-${var.name}-staging"
  project                     = var.project
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = true
}
resource "google_vertex_ai_reasoning_engine" "agent" {
  for_each     = var.agents
  project      = var.project
  region       = var.region
  display_name = each.key
  description  = "Agent ${each.key} de ShopAssist (${each.value})"
  spec {
    agent_framework = each.value
    service_account = google_service_account.component[each.key].email
    package_spec {
      pickle_object_gcs_uri    = "gs://${google_storage_bucket.staging.name}/${each.key}/agent.pkl"
      dependency_files_gcs_uri = "gs://${google_storage_bucket.staging.name}/${each.key}/dependencies.tar.gz"
      requirements_gcs_uri     = "gs://${google_storage_bucket.staging.name}/${each.key}/requirements.txt"
      python_version           = "3.12"
    }
  }
  depends_on = [google_project_service.api]
}

# --- API sur Cloud Run (module 8.8) ------------------------------------------------------------------
resource "google_cloud_run_v2_service" "api" {
  name     = "${var.name}-api"
  project  = var.project
  location = var.region
  template {
    service_account = google_service_account.component["api"].email
    containers {
      image = var.api_image
      ports { container_port = 8080 }
      env {
        name  = "CLOUD"
        value = "gcp"
      }
      env {
        name  = "ORCHESTRATOR_RESOURCE"
        value = google_vertex_ai_reasoning_engine.agent["orchestrator"].id
      }
    }
    scaling { min_instance_count = 0 }
  }
  depends_on = [google_project_service.api]
}
resource "google_cloud_run_v2_service_iam_member" "public" {
  name     = google_cloud_run_v2_service.api.name
  project  = var.project
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers" # l'API authentifie elle-même les clients (jeton)
}

# --- Console sur Firebase Hosting (module 8.8) -------------------------------------------------------
resource "google_firebase_hosting_site" "console" {
  provider = google-beta
  project  = var.project
  site_id  = "${var.project}-${var.name}-console"
}

# --- Périmètre VPC Service Controls (module 9.3), créé seulement si une politique d'accès est fournie ---
resource "google_access_context_manager_service_perimeter" "this" {
  count          = var.access_policy_id == null ? 0 : 1
  parent         = "accessPolicies/${var.access_policy_id}"
  name           = "accessPolicies/${var.access_policy_id}/servicePerimeters/${replace(var.name, "-", "_")}"
  title          = var.name
  perimeter_type = "PERIMETER_TYPE_REGULAR"
  status {
    resources           = ["projects/${data.google_project.this.number}"]
    restricted_services = ["aiplatform.googleapis.com", "storage.googleapis.com", "secretmanager.googleapis.com", "run.googleapis.com"]
  }
}

# --- Alerte sur le taux d'erreur des agents (module 9.4) -----------------------------------------------
resource "google_monitoring_notification_channel" "email" {
  project      = var.project
  display_name = "Équipe ShopAssist"
  type         = "email"
  labels       = { email_address = var.alert_email }
}
resource "google_monitoring_alert_policy" "errors" {
  project      = var.project
  display_name = "ShopAssist : taux d'erreur de l'API > 5 %"
  combiner     = "OR"
  conditions {
    display_name = "Erreurs 5xx Cloud Run"
    condition_threshold {
      filter          = "resource.type = \"cloud_run_revision\" AND metric.type = \"run.googleapis.com/request_count\" AND metric.labels.response_code_class = \"5xx\""
      comparison      = "COMPARISON_GT"
      threshold_value = 5
      duration        = "300s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_RATE"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.email.id]
}

output "api_url" { value = google_cloud_run_v2_service.api.uri }
output "console_site" { value = google_firebase_hosting_site.console.site_id }
output "agent_resources" { value = { for k, a in google_vertex_ai_reasoning_engine.agent : k => a.id } }
output "model_armor_template" { value = google_model_armor_template.this.id }
