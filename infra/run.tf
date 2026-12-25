resource "google_artifact_registry_repository" "images" {
  repository_id = local.app
  location      = var.region
  format        = "DOCKER"

  # The free tier is 0.5 GB for the whole billing account.
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 2
    }
  }
  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "86400s"
    }
  }

  depends_on = [google_project_service.this]
}

resource "google_service_account" "runtime" {
  account_id   = local.app
  display_name = "Client file onboarding: runtime"
}

# Terraform creates the secret but never sees its value, so the value is not in the state.
resource "google_secret_manager_secret" "database_url" {
  secret_id = "${local.app}-database-url"
  replication {
    auto {}
  }

  depends_on = [google_project_service.this]
}

resource "google_secret_manager_secret_iam_member" "runtime_reads_database_url" {
  secret_id = google_secret_manager_secret.database_url.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}

resource "google_cloud_run_v2_service" "app" {
  name                = local.app
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true

  template {
    labels                           = local.labels
    service_account                  = google_service_account.runtime.email
    timeout                          = "60s"
    max_instance_request_concurrency = 40

    scaling {
      min_instance_count = 0
      # Caps the cost, and keeps the in-memory rate limit exact.
      max_instance_count = 1
    }

    containers {
      # Placeholder for the first apply. The deploy workflow sets the real image.
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      resources {
        limits            = { cpu = "1", memory = "512Mi" }
        cpu_idle          = true # Pay only while a request is running.
        startup_cpu_boost = true
      }

      env {
        name  = "PUBSUB_TOPIC"
        value = google_pubsub_topic.files.id
      }
      env {
        name  = "PUSH_AUDIENCE"
        value = local.push_audience
      }
      env {
        name  = "PUSH_SERVICE_ACCOUNT"
        value = google_service_account.push.email
      }
      env {
        name = "DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.database_url.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].containers[0].image, client, client_version]
  }

  depends_on = [google_secret_manager_secret_iam_member.runtime_reads_database_url]
}

# The page is public. The Pub/Sub endpoints check their caller's token in app/push.py.
resource "google_cloud_run_v2_service_iam_member" "public" {
  name     = google_cloud_run_v2_service.app.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

output "url" {
  value = google_cloud_run_v2_service.app.uri
}
