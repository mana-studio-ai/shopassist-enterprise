terraform {
  required_version = ">= 1.11"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.51" }
    azuread = { source = "hashicorp/azuread", version = "~> 3.6" }
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
    google  = { source = "hashicorp/google", version = "~> 7.10" }
  }
}
