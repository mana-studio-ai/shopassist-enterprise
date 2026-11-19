# Clé KMS gérée par l'entreprise (module 5.3) : mémoire AgentCore, base vectorielle, garde-fou, secrets, images,
# journaux. La politique de clé délègue à IAM (racine du compte) et autorise CloudWatch Logs pour les groupes chiffrés.
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}
variable "name" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}
data "aws_caller_identity" "me" {}
data "aws_region" "current" {}

resource "aws_kms_key" "this" {
  description             = "Clé ShopAssist (${var.name})"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "DelegationIAM", Effect = "Allow", Action = "kms:*", Resource = "*",
      Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.me.account_id}:root" } },
      { Sid       = "JournauxCloudWatch", Effect = "Allow", Resource = "*",
        Principal = { Service = "logs.${data.aws_region.current.region}.amazonaws.com" },
        Action    = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"],
      Condition = { ArnLike = { "kms:EncryptionContext:aws:logs:arn" = "arn:aws:logs:${data.aws_region.current.region}:${data.aws_caller_identity.me.account_id}:log-group:*" } } },
    ]
  })
  tags = var.tags
}
resource "aws_kms_alias" "this" {
  name          = "alias/${var.name}"
  target_key_id = aws_kms_key.this.key_id
}
output "key_arn" { value = aws_kms_key.this.arn }
