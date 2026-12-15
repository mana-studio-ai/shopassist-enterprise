variable "project" {
  type    = string
  default = "shopassist"
}
variable "environment" {
  type    = string
  default = "dev"
}
variable "location" {
  type    = string
  default = "swedencentral"
}
variable "deployment_type" {
  type        = string
  default     = "DataZoneStandard"
  description = "Les politiques OPA (policies/terraform) refusent tout autre type"
}
variable "chat_main" {
  type        = object({ model = string, version = string, capacity = number })
  description = "Déploiement chat-main-eu (versions.md)"
}
variable "chat_small" {
  type        = object({ model = string, version = string, capacity = number })
  description = "Déploiement chat-small-eu (versions.md)"
}
variable "embedding" {
  type        = object({ model = string, version = string, capacity = number })
  description = "Déploiement embed-eu (Foundry Memory, 6.6)"
}
variable "enable_key_vault" {
  type    = bool
  default = false
}
variable "enable_private_endpoint" {
  type        = bool
  default     = false
  description = "7.3 : VNet + Private Endpoint du Key Vault (payant, ≈ 0,01 €/h)"
}
variable "admin_ip" {
  type        = string
  default     = null
  description = "Adresse publique du poste qui lance Terraform, admise par le Key Vault quand le Private Endpoint est actif"
}
variable "enable_apim" {
  type        = bool
  default     = false
  description = "7.2 : API Management Basic v2 (payant, ≈ 0,24 €/h)"
}
variable "carrier_api_key" {
  type        = string
  sensitive   = true
  default     = null
  description = "Clé fictive du transporteur (CARRIER_API_KEY de .env), écrite dans le Key Vault si activé"
}
variable "foundry_project_name" {
  type        = string
  default     = null
  description = "Nom du projet Foundry (par défaut : <projet>-<environnement>)"
}
variable "foundry_account_name" {
  type        = string
  default     = null
  description = "Nom (et sous-domaine) de la ressource Foundry (par défaut : <projet>-<environnement>-resource)"
}
