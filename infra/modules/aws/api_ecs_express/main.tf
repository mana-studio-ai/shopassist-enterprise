# API sur ECS Express Mode (module 4.9) : service Fargate + ALB HTTPS créés par Express Mode.
# L'orchestrateur est désigné par son nom (agentcore://orchestrator) et appelé avec le jeton du client (JWT, 5.1).
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}
variable "name" { type = string }
variable "image" { type = string }
variable "environment" { type = map(string) }
variable "orchestrator_arn" { type = string }
variable "canary_orchestrator_arn" {
  description = "Module 15.5 : orchestrateur de la nouvelle version (canary), vide sans canary"
  type        = string
  default     = ""
}
variable "tags" {
  type    = map(string)
  default = {}
}
data "aws_iam_policy_document" "ecs_tasks" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}
data "aws_iam_policy_document" "ecs_infra" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs.amazonaws.com"]
    }
  }
}
resource "aws_iam_role" "execution" {
  name               = "${var.name}-api-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks.json
  tags               = var.tags
}
resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}
resource "aws_iam_role" "task" {
  name               = "${var.name}-api-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks.json
  tags               = var.tags
}
locals {
  orchestrators = compact([var.orchestrator_arn, var.canary_orchestrator_arn])
  invoke_arns   = concat(local.orchestrators, [for a in local.orchestrators : "${a}/runtime-endpoint/*"])
}
resource "aws_iam_role_policy" "task" {
  name = "api"
  role = aws_iam_role.task.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["bedrock-agentcore:InvokeAgentRuntime"],
    Resource = local.invoke_arns },
    # Résolution du nom agentcore://orchestrator (aucun ARN dans la configuration du conteneur)
    { Effect = "Allow", Action = ["bedrock-agentcore:ListAgentRuntimes"], Resource = "*" },
  ] })
}
resource "aws_iam_role" "infrastructure" {
  name               = "${var.name}-api-infrastructure"
  assume_role_policy = data.aws_iam_policy_document.ecs_infra.json
  tags               = var.tags
}
resource "aws_iam_role_policy_attachment" "infrastructure" {
  role       = aws_iam_role.infrastructure.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices"
}
resource "aws_ecs_express_gateway_service" "api" {
  service_name            = "${var.name}-api"
  execution_role_arn      = aws_iam_role.execution.arn
  infrastructure_role_arn = aws_iam_role.infrastructure.arn
  task_role_arn           = aws_iam_role.task.arn
  cpu                     = "512"
  memory                  = "1024"
  cpu_architecture        = "ARM64" # image construite sur Graviton (module images), comme les runtimes
  health_check_path       = "/health"
  scaling_target = [{ min_task_count = 1, max_task_count = 1, auto_scaling_metric = "AVERAGE_CPU",
  auto_scaling_target_value = 60 }]
  primary_container {
    image          = var.image
    container_port = 8080
    dynamic "environment" {
      for_each = var.environment
      content {
        name  = environment.key
        value = environment.value
      }
    }
  }
  wait_for_steady_state = true
  tags                  = var.tags
  # La suppression retire aussi l'ALB, les groupes cibles et la mise à l'échelle : souvent plus de 20 min (délai par
  # défaut du provider), avec le rôle d'infrastructure et ses droits encore en place jusqu'au bout.
  timeouts {
    create = "30m"
    delete = "45m"
  }
  depends_on = [aws_iam_role_policy.task, aws_iam_role_policy_attachment.execution,
  aws_iam_role_policy_attachment.infrastructure]
}
# endpoint contient déjà le schéma (https://…on.aws) : on ne l'ajoute que s'il manque
output "api_url" { value = "https://${trimprefix(aws_ecs_express_gateway_service.api.ingress_paths[0].endpoint, "https://")}" }
