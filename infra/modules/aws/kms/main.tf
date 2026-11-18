# Clé KMS gérée par l'entreprise : mémoire, base de connaissances, garde-fou (module 5.3)
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}
variable "name" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}
resource "aws_kms_key" "this" {
  description             = "Clé ShopAssist (${var.name})"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  tags                    = var.tags
}
resource "aws_kms_alias" "this" {
  name          = "alias/${var.name}"
  target_key_id = aws_kms_key.this.key_id
}
output "key_arn" { value = aws_kms_key.this.arn }
