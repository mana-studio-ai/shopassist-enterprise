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
variable "models" {
  type = map(object({ name = string, version = string, capacity = number }))
}
variable "alert_email" { type = string }
variable "acr_image_prefix" {
  type        = string
  description = "Registre d'images (sortie acr_login_server d'un premier apply, ou registre existant)"
}
variable "image_tag" {
  type    = string
  default = "1.0.0"
}
variable "carrier_api_key" {
  type      = string
  sensitive = true
  default   = "demo-carrier-key"
}
