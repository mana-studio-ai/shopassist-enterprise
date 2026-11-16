# Backend du state : les valeurs propres à ton compte sont dans infra/backend-<cloud>.hcl (make bootstrap-state)
terraform {
  backend "s3" {
    key          = "envs/aws/terraform.tfstate"
    use_lockfile = true # verrou natif S3, sans DynamoDB
    encrypt      = true
  }
}
