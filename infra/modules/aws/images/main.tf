# Images des conteneurs (module 5.6) : dépôts ECR et construction arm64 dans CodeBuild.
# AgentCore Runtime n'exécute que des images arm64 ; un poste x86 ne les construit pas sans émulation. Comme le CLI
# AgentCore, on les construit donc dans CodeBuild sur processeur Graviton : make aws-tf-images envoie le code
# (git archive) dans le bucket des sources, lance la construction et attend la fin.
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}

variable "project" { type = string }
variable "components" {
  type        = map(string)
  description = "Composant -> Dockerfile (chemin depuis la racine du dépôt)"
}
variable "kms_key_arn" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}

data "aws_caller_identity" "me" {}
data "aws_region" "current" {}

locals {
  registry = "${data.aws_caller_identity.me.account_id}.dkr.ecr.${data.aws_region.current.region}.amazonaws.com"
  # « orders=agents/orders-strands/Dockerfile ... » : liste lue par le buildspec
  build_list = join(" ", [for c, df in var.components : "${c}=${df}"])
}

resource "aws_ecr_repository" "component" {
  for_each             = var.components
  name                 = "${var.project}-${each.key}"
  image_tag_mutability = "IMMUTABLE" # une étiquette = un commit (make aws-tf-images)
  force_delete         = true
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = var.kms_key_arn
  }
  tags = var.tags
}

resource "aws_ecr_lifecycle_policy" "component" {
  for_each   = aws_ecr_repository.component
  repository = each.value.name
  policy = jsonencode({ rules = [{ rulePriority = 1, description = "Garder les 5 dernières images",
  selection = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }, action = { type = "expire" } }] })
}

# --- Bucket des sources envoyées à CodeBuild ---------------------------------------------------------
resource "aws_s3_bucket" "sources" {
  # checkov:skip=CKV_AWS_18:archives de construction éphémères (7 jours), sans journal d'accès
  # checkov:skip=CKV_AWS_144:archives éphémères, réplication inter-régions inutile
  # checkov:skip=CKV2_AWS_62:aucune notification attendue sur ces archives
  bucket_prefix = "${var.project}-build-"
  force_destroy = true
  tags          = var.tags
}
resource "aws_s3_bucket_public_access_block" "sources" {
  bucket                  = aws_s3_bucket.sources.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_versioning" "sources" {
  bucket = aws_s3_bucket.sources.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "sources" {
  bucket = aws_s3_bucket.sources.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.kms_key_arn
    }
  }
}
resource "aws_s3_bucket_lifecycle_configuration" "sources" {
  bucket = aws_s3_bucket.sources.id
  rule {
    id     = "archives-7-jours"
    status = "Enabled"
    filter {}
    expiration { days = 7 }
    noncurrent_version_expiration { noncurrent_days = 1 }
    abort_incomplete_multipart_upload { days_after_initiation = 1 }
  }
}

# --- Projet CodeBuild arm64 -----------------------------------------------------------------------------
resource "aws_iam_role" "build" {
  name = "${var.project}-image-build"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Principal = { Service = "codebuild.amazonaws.com" }, Action = "sts:AssumeRole",
  Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.me.account_id } } }] })
  tags = var.tags
}
resource "aws_iam_role_policy" "build" {
  role = aws_iam_role.build.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
      { Effect = "Allow", Action = ["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:DescribeImages"],
      Resource = [for r in aws_ecr_repository.component : r.arn] },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:GetObjectVersion"], Resource = "${aws_s3_bucket.sources.arn}/*" },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey"], Resource = [var.kms_key_arn] },
      { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = "arn:aws:logs:${data.aws_region.current.region}:${data.aws_caller_identity.me.account_id}:log-group:/aws/codebuild/${var.project}-images*" }
    ]
  })
}

resource "aws_codebuild_project" "images" {
  # checkov:skip=CKV_AWS_316:mode privilégié indispensable pour docker build dans CodeBuild (projet dédié aux images)
  name           = "${var.project}-images"
  description    = "Construction des images arm64 de ShopAssist (make aws-tf-images)"
  service_role   = aws_iam_role.build.arn
  build_timeout  = 60
  encryption_key = var.kms_key_arn
  artifacts { type = "NO_ARTIFACTS" }
  source {
    type      = "S3"
    location  = "${aws_s3_bucket.sources.id}/source.zip"
    buildspec = <<-EOT
      version: 0.2
      phases:
        pre_build:
          commands:
            - aws ecr get-login-password | docker login --username AWS --password-stdin ${local.registry}
        build:
          commands:
            - |
              for item in ${local.build_list}; do
                name=$${item%%=*}; dockerfile=$${item#*=}
                docker build --quiet -f "$dockerfile" -t "${local.registry}/${var.project}-$name:$IMAGE_TAG" .
                docker push --quiet "${local.registry}/${var.project}-$name:$IMAGE_TAG"
                echo "image ${var.project}-$name:$IMAGE_TAG poussée"
              done
    EOT
  }
  environment {
    type            = "ARM_CONTAINER"
    image           = "aws/codebuild/amazonlinux-aarch64-standard:3.0"
    compute_type    = "BUILD_GENERAL1_LARGE"
    privileged_mode = true # docker build dans le conteneur de construction
    environment_variable {
      name  = "IMAGE_TAG"
      value = "latest"
    }
  }
  logs_config {
    cloudwatch_logs { group_name = "/aws/codebuild/${var.project}-images" }
  }
  tags = var.tags
}

output "registry" { value = local.registry }
output "repository_arns" { value = { for k, r in aws_ecr_repository.component : k => r.arn } }
output "sources_bucket" { value = aws_s3_bucket.sources.id }
output "build_project" { value = aws_codebuild_project.images.name }
