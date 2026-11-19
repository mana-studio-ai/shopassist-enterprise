# API transporteur de démonstration (module 4.6) : Lambda derrière une URL de fonction, protégée par une clé d'API.
# La passerelle l'appelle avec la clé rangée dans le coffre de jetons d'AgentCore Identity (fournisseur carrier).
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.51" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
    random  = { source = "hashicorp/random", version = "~> 3.7" }
  }
}

variable "project" { type = string }
variable "kms_key_arn" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}

resource "random_password" "api_key" {
  length  = 32
  special = false
}

data "archive_file" "carrier" {
  type                    = "zip"
  output_path             = "${path.module}/.build/carrier.zip"
  source_content_filename = "app.py"
  source_content          = <<-EOT
    import json, os
    EVENTS = {"6A12345678901": ["2026-09-21 Pris en charge", "2026-09-22 En transit", "2026-09-23 Livré"],
              "XY987654321FR": ["2026-10-06 Pris en charge", "2026-10-07 En transit", "2026-10-08 En cours de livraison"]}
    def handler(event, _ctx):
        headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
        if headers.get("x-api-key") != os.environ["CARRIER_API_KEY"]:
            return {"statusCode": 401, "body": json.dumps({"message": "clé d'API invalide"})}
        tracking = event.get("rawPath", "").rstrip("/").rsplit("/", 1)[-1]
        if tracking not in EVENTS:
            return {"statusCode": 404, "body": json.dumps({"message": "expédition inconnue"})}
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"tracking_number": tracking, "events": EVENTS[tracking]}, ensure_ascii=False)}
  EOT
}

resource "aws_iam_role" "carrier" {
  name = "${var.project}-carrier-mock-role"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }] })
  tags = var.tags
}
resource "aws_iam_role_policy_attachment" "carrier" {
  role       = aws_iam_role.carrier.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}
resource "aws_lambda_function" "carrier" {
  # checkov:skip=CKV_AWS_116:appel synchrone par URL de fonction, une file d'erreurs (DLQ) ne s'applique pas
  # checkov:skip=CKV_AWS_117:API publique de démonstration, sans ressource privée à joindre
  # checkov:skip=CKV_AWS_272:code fourni par Terraform, signature de code non utilisée dans la formation
  # checkov:skip=CKV_AWS_115:API de démonstration à faible trafic
  function_name    = "${var.project}-carrier-mock"
  role             = aws_iam_role.carrier.arn
  runtime          = "python3.12"
  handler          = "app.handler"
  filename         = data.archive_file.carrier.output_path
  source_code_hash = data.archive_file.carrier.output_base64sha256
  timeout          = 10
  kms_key_arn      = var.kms_key_arn
  environment {
    variables = { CARRIER_API_KEY = random_password.api_key.result }
  }
  tracing_config { mode = "Active" }
  tags = var.tags
}
resource "aws_lambda_function_url" "carrier" {
  # checkov:skip=CKV_AWS_258:API publique de démonstration, protégée par la clé d'API (en-tête x-api-key)
  function_name      = aws_lambda_function.carrier.function_name
  authorization_type = "NONE"
}
# URL publique : droits d'appel par l'URL (les deux sont exigés depuis octobre 2025)
resource "aws_lambda_permission" "url" {
  # checkov:skip=CKV_AWS_301:API publique de démonstration voulue, protégée par la clé d'API x-api-key
  statement_id           = "url-publique"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.carrier.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}
resource "aws_lambda_permission" "url_invoke" {
  # checkov:skip=CKV_AWS_301:API publique de démonstration voulue, protégée par la clé d'API x-api-key
  statement_id             = "url-publique-invoke"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.carrier.function_name
  principal                = "*"
  invoked_via_function_url = true
}

output "url" { value = trimsuffix(aws_lambda_function_url.carrier.function_url, "/") }
output "api_key" {
  value     = random_password.api_key.result
  sensitive = true
}
