# Réseau privé (module 5.3) : VPC sans accès Internet, sous-réseaux dans les zones prises en charge par AgentCore
# (euc1-az1 à az3 à Francfort) et endpoints d'interface (PrivateLink) vers les services appelés par les runtimes.
# Créé seulement avec private_network = true : environ 0,01 € par heure, par endpoint et par zone (9 endpoints
# d'interface sur 2 zones : 4 € par jour environ), d'où l'option désactivée par défaut dans la formation.
terraform {
  required_version = ">= 1.11"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 6.51" } }
}
variable "name" { type = string }
variable "cidr" {
  type    = string
  default = "10.40.0.0/16"
}
variable "zone_ids" {
  type        = list(string)
  default     = ["euc1-az1", "euc1-az2"]
  description = "Identifiants de zone (stables d'un compte à l'autre) pris en charge par AgentCore Runtime"
}
variable "tags" {
  type    = map(string)
  default = {}
}
data "aws_region" "current" {}

resource "aws_vpc" "this" {
  # checkov:skip=CKV2_AWS_11:journaux de flux non activés dans la formation (coût), à activer en production
  cidr_block           = var.cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = merge(var.tags, { Name = var.name })
}
resource "aws_default_security_group" "this" {
  vpc_id = aws_vpc.this.id # groupe par défaut sans aucune règle (aucun trafic)
  tags   = var.tags
}
resource "aws_subnet" "private" {
  count                = length(var.zone_ids)
  vpc_id               = aws_vpc.this.id
  cidr_block           = cidrsubnet(var.cidr, 8, count.index)
  availability_zone_id = var.zone_ids[count.index]
  tags                 = merge(var.tags, { Name = "${var.name}-private-${count.index}" })
}
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.this.id
  tags   = merge(var.tags, { Name = "${var.name}-private" })
}
resource "aws_route_table_association" "private" {
  count          = length(aws_subnet.private)
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}
resource "aws_security_group" "endpoints" {
  name        = "${var.name}-endpoints"
  description = "Runtimes AgentCore et endpoints d'interface (HTTPS interne au VPC)"
  vpc_id      = aws_vpc.this.id
  ingress {
    description = "HTTPS depuis le VPC"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = [var.cidr]
  }
  egress {
    description = "HTTPS vers les endpoints du VPC"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = [var.cidr]
  }
  tags = var.tags
}
resource "aws_vpc_endpoint" "interface" {
  for_each = toset(["bedrock-runtime", "bedrock-agent-runtime", "bedrock-agentcore", "bedrock-agentcore-control",
  "ecr.api", "ecr.dkr", "secretsmanager", "logs", "xray"])
  vpc_id              = aws_vpc.this.id
  service_name        = "com.amazonaws.${data.aws_region.current.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = aws_subnet.private[*].id
  security_group_ids  = [aws_security_group.endpoints.id]
  private_dns_enabled = true
  tags                = merge(var.tags, { Name = "${var.name}-${each.key}" })
}
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.this.id
  service_name      = "com.amazonaws.${data.aws_region.current.region}.s3"
  vpc_endpoint_type = "Gateway" # couches des images ECR (gratuit)
  route_table_ids   = [aws_route_table.private.id]
  tags              = merge(var.tags, { Name = "${var.name}-s3" })
}
output "vpc_id" { value = aws_vpc.this.id }
output "private_subnet_ids" { value = aws_subnet.private[*].id }
output "security_group_id" { value = aws_security_group.endpoints.id }
