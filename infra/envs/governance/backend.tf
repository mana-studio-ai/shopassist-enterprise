# Backend du state : les valeurs propres à ton compte sont dans infra/backend-<cloud>.hcl (make bootstrap-state)
terraform {
  backend "s3" {
    key          = "envs/governance/terraform.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}
