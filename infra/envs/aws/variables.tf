variable "project" {
  type    = string
  default = "shopassist"
}
variable "environment" {
  type    = string
  default = "dev"
}
variable "region" {
  type    = string
  default = "eu-central-1"
}
variable "alert_email" { type = string }
variable "image_tag" {
  type    = string
  default = "1.0.0"
}
variable "model_main" {
  type        = string
  description = "Profil d'inférence européen du modèle principal (préfixe eu.)"
}
variable "model_small" {
  type        = string
  description = "Profil d'inférence européen du petit modèle (préfixe eu.)"
}
variable "pii_action" {
  type    = string
  default = "ANONYMIZE"
}
