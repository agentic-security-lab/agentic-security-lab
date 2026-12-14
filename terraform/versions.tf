terraform {
  required_version = ">= 1.8.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.0"
    }
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.0"
    }
    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 3.0"
    }
  }

  # Partial backend. The pipeline supplies resource group, storage account,
  # container, and state key at init (backendAzureRm* variable-group values).
  backend "azurerm" {}
}

provider "azurerm" {
  features {}
}

provider "azapi" {}

provider "azuread" {}