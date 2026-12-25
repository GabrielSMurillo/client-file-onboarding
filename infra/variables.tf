variable "project_id" {
  type        = string
  description = "Google Cloud project that holds the demo."
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "github_repository" {
  type        = string
  description = "The only repository allowed to deploy, as owner/name."
  default     = "GabrielSMurillo/client-file-onboarding"
}

variable "github_repository_id" {
  type        = string
  description = "Numeric id of that repository. Unlike the name, it can never be reused."
  default     = "1508234468"
}
