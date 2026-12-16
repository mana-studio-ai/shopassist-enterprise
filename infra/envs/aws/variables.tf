variable "project" {
  type    = string
  default = "shopassist"
}
variable "environment" {
  type        = string
  default     = "dev"
  description = "Suffixe des noms (runtimes shopassist_dev_*) et cible AGENTCORE_TARGET des conteneurs"
}
variable "region" {
  type    = string
  default = "eu-central-1"
}
variable "image_tag" {
  type        = string
  description = "Étiquette des images (commit) de la production : écrite dans images.auto.tfvars par make aws-tf-images"
  default     = "latest"
}
variable "staging" {
  type        = bool
  description = "Module 15 : préproduction à côté de la production (runtimes shopassist_staging_* et API dédiée)"
  default     = false
}
variable "canary_percent" {
  type        = number
  description = "Module 15.5 : part des conversations de production envoyée à la nouvelle version (0 = pas de canary)"
  default     = 0
}
variable "image_tag_staging" {
  type        = string
  description = "Étiquette des images de la préproduction (pipeline app, job deploy-staging) ; vide = image_tag"
  default     = ""
}
variable "model_main" {
  type        = string
  description = "Profil d'inférence européen du modèle principal (préfixe eu.)"
}
variable "model_main_staging" {
  type        = string
  description = "Modèle principal de la préproduction (celui du manifeste en cours de validation) ; vide = model_main"
  default     = ""
}
variable "model_small" {
  type        = string
  description = "Profil d'inférence européen du petit modèle (préfixe eu.)"
}
variable "pii_action" {
  type    = string
  default = "ANONYMIZE"
}
variable "policy_mode" {
  type        = string
  default     = "ENFORCE"
  description = "Mode du moteur de politiques sur la passerelle : ENFORCE ou LOG_ONLY (module 5.2)"
}
variable "evaluation_sampling" {
  type        = number
  default     = 10
  description = "Pourcentage des sessions de l'orchestrateur évaluées en ligne (module 5.5)"
}
variable "private_network" {
  type        = bool
  default     = false
  description = "Runtimes dans un VPC privé avec endpoints d'interface (module 5.3) : environ 4 € par jour en plus"
}

variable "test_password" {
  description = "Mot de passe des clients de test sarah, karim et ops : TEST_PASSWORD du .env, recopié dans terraform.tfvars"
  type        = string
  sensitive   = true
}

variable "orchestrator_extra_env" {
  description = "Module 10 : variables multi-cloud de l'orchestrateur (fichier multicloud.auto.tfvars écrit par make mc-wire)"
  type        = map(string)
  default     = {}
}

variable "enable_loyalty" {
  description = "Défi final (module 18) : déploie l'agent Fidélité, ses outils, sa cible de passerelle et ses politiques"
  type        = bool
  default     = false
}
