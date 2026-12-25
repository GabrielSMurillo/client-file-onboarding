resource "google_pubsub_topic" "files" {
  name       = "${local.app}-files"
  depends_on = [google_project_service.this]
}

resource "google_pubsub_topic" "dead_letters" {
  name       = "${local.app}-dead-letters"
  depends_on = [google_project_service.this]
}

resource "google_pubsub_topic_iam_member" "runtime_publishes" {
  topic  = google_pubsub_topic.files.id
  role   = "roles/pubsub.publisher"
  member = google_service_account.runtime.member
}

# Identity that Pub/Sub uses when it calls the service. It has no roles.
resource "google_service_account" "push" {
  account_id   = "client-file-push"
  display_name = "Client file onboarding: Pub/Sub push"
}

resource "google_pubsub_subscription" "deliver" {
  name  = "${local.app}-deliver"
  topic = google_pubsub_topic.files.id

  ack_deadline_seconds       = 60
  message_retention_duration = "86400s"
  expiration_policy {
    ttl = "" # Never expire, even if nobody visits for a month.
  }

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.app.uri}/internal/pubsub/deliver"
    oidc_token {
      service_account_email = google_service_account.push.email
      audience              = local.push_audience
    }
  }

  retry_policy {
    minimum_backoff = "1s"
    maximum_backoff = "10s"
  }

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead_letters.id
    max_delivery_attempts = 5 # MAX_ATTEMPTS in app/broker.py
  }
}

resource "google_pubsub_subscription" "dead_letter" {
  name  = "${local.app}-dead-letter"
  topic = google_pubsub_topic.dead_letters.id

  ack_deadline_seconds       = 60
  message_retention_duration = "86400s"
  expiration_policy {
    ttl = ""
  }

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.app.uri}/internal/pubsub/dead-letter"
    oidc_token {
      service_account_email = google_service_account.push.email
      audience              = local.push_audience
    }
  }

  retry_policy {
    minimum_backoff = "1s"
    maximum_backoff = "60s"
  }
}

# Pub/Sub forwards dead letters with its own service agent. Without these two grants it
# neither counts attempts nor forwards anything.
locals {
  pubsub_agent = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

resource "google_pubsub_topic_iam_member" "agent_forwards" {
  topic  = google_pubsub_topic.dead_letters.id
  role   = "roles/pubsub.publisher"
  member = local.pubsub_agent
}

resource "google_pubsub_subscription_iam_member" "agent_acknowledges" {
  subscription = google_pubsub_subscription.deliver.id
  role         = "roles/pubsub.subscriber"
  member       = local.pubsub_agent
}
