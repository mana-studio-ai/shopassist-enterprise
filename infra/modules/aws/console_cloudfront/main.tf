# Console : bucket S3 privé + CloudFront avec Origin Access Control (module 4.10)
# Le contenu (build Vite et config.json) est envoyé par make aws-tf-console après l'apply.
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}
variable "name" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}
resource "aws_s3_bucket" "site" {
  # checkov:skip=CKV_AWS_18:site statique de démonstration, sans journal d'accès (coût)
  # checkov:skip=CKV_AWS_144:site reconstruit à chaque déploiement, réplication inter-régions inutile
  # checkov:skip=CKV2_AWS_62:aucune notification attendue
  # checkov:skip=CKV_AWS_145:SSE-S3 (AES-256) : une clé KMS demanderait d'autoriser CloudFront à déchiffrer
  bucket_prefix = "${var.name}-console-"
  force_destroy = true
  tags          = var.tags
}
resource "aws_s3_bucket_public_access_block" "site" {
  bucket                  = aws_s3_bucket.site.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_versioning" "site" {
  bucket = aws_s3_bucket.site.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}
resource "aws_s3_bucket_lifecycle_configuration" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    id     = "anciennes-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration { noncurrent_days = 7 }
    abort_incomplete_multipart_upload { days_after_initiation = 1 }
  }
}
resource "aws_cloudfront_origin_access_control" "oac" {
  name                              = "${var.name}-console-oac"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}
resource "aws_cloudfront_response_headers_policy" "security" {
  name = "${var.name}-console-security"
  security_headers_config {
    content_type_options { override = true }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = true
      preload                    = true
      override                   = true
    }
  }
}
resource "aws_cloudfront_distribution" "site" {
  # checkov:skip=CKV_AWS_68:pas de WAF sur la Console de démonstration (coût fixe mensuel), à ajouter en production
  # checkov:skip=CKV2_AWS_47:pas de WAF (voir CKV_AWS_68)
  # checkov:skip=CKV_AWS_86:journaux d'accès CloudFront non activés (coût), CloudWatch suffit pour la formation
  # checkov:skip=CKV_AWS_310:une seule origine (bucket S3), basculement inutile
  # checkov:skip=CKV_AWS_374:Console ouverte à tous les pays européens, sans restriction géographique
  # checkov:skip=CKV2_AWS_42:domaine CloudFront par défaut, pas de nom de domaine propre dans la formation
  # checkov:skip=CKV_AWS_174:certificat CloudFront par défaut (TLS 1.2 négocié côté navigateur)
  enabled             = true
  default_root_object = "index.html"
  comment             = "Console ShopAssist"
  origin {
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_id                = "console"
    origin_access_control_id = aws_cloudfront_origin_access_control.oac.id
  }
  default_cache_behavior {
    target_origin_id           = "console"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6" # CachingOptimized (politique gérée)
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id
  }
  restrictions {
    geo_restriction { restriction_type = "none" }
  }
  viewer_certificate { cloudfront_default_certificate = true }
  tags = var.tags
}
resource "aws_s3_bucket_policy" "site" {
  bucket = aws_s3_bucket.site.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Service = "cloudfront.amazonaws.com" }, Action = "s3:GetObject", Resource = "${aws_s3_bucket.site.arn}/*",
  Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.site.arn } } }] })
}
output "bucket" { value = aws_s3_bucket.site.id }
output "distribution_id" { value = aws_cloudfront_distribution.site.id }
output "console_url" { value = "https://${aws_cloudfront_distribution.site.domain_name}" }
