terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
  }

  # The bucket name is passed at init: terraform init -backend-config="bucket=..."
  backend "gcs" {
    prefix = "client-file-onboarding"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region

  default_labels = local.labels
}

locals {
  app    = "client-file-onboarding"
  labels = { app = local.app, env = "prod", owner = "gabriel" }
  # Any fixed string works as the audience. A name avoids depending on the service URL.
  push_audience = "${local.app}-push"
}

data "google_project" "this" {}

resource "google_project_service" "this" {
  for_each = toset([
    "artifactregistry.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "pubsub.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "sts.googleapis.com",
  ])

  service = each.value
  # Other services share this project.
  disable_on_destroy = false
}
