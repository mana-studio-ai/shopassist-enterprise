variable "name" {
  type        = string
  description = "Nom du garde-fou"
}

variable "pii_action" {
  type        = string
  description = "Action sur les données personnelles : BLOCK ou ANONYMIZE"
  default     = "ANONYMIZE"
  validation {
    condition     = contains(["BLOCK", "ANONYMIZE"], var.pii_action)
    error_message = "pii_action doit valoir BLOCK ou ANONYMIZE."
  }
}

variable "prompt_attack_strength" {
  type        = string
  description = "Niveau du filtre d'attaques de prompt : LOW, MEDIUM ou HIGH"
  default     = "HIGH"
}

variable "grounding_threshold" {
  type    = number
  default = 0.75
}

variable "kms_key_arn" {
  type    = string
  default = null
}

variable "tags" {
  type    = map(string)
  default = {}
}
