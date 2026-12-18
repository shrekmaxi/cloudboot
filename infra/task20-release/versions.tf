terraform {
  required_version = "= 1.17.3"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "= 8.12.0"
    }
  }
}

provider "google" {
  project                         = "abstract-lane-453912-q1"
  region                          = "us-west1"
  add_terraform_attribution_label = false
  access_token                    = var.plan_only ? "task20-offline-preview-placeholder" : null
}
