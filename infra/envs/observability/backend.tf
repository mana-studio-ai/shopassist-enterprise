# Backend du state : les valeurs propres à ton compte sont dans infra/backend-<cloud>.hcl (make bootstrap-state)
terraform {
  backend "azurerm" { key = "envs/observability/terraform.tfstate" }
}
