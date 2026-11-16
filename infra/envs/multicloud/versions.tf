terraform {
  required_version = ">= 1.11"
  required_providers {
    aws         = { source = "hashicorp/aws", version = "~> 6.51" }
    azurerm     = { source = "hashicorp/azurerm", version = "~> 4.50" }
    azapi       = { source = "azure/azapi", version = "~> 2.7" }
    azuread     = { source = "hashicorp/azuread", version = "~> 3.6" }
    google      = { source = "hashicorp/google", version = "~> 7.10" }
    google-beta = { source = "hashicorp/google-beta", version = "~> 7.10" }
    external    = { source = "hashicorp/external", version = "~> 2.3" }
  }
}
