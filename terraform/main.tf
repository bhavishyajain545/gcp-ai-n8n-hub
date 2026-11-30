# The cluster, Keycloak, Postgres, tunnel, MCP gateway (project 1) and LLM door (project 2) already exist.
# n8n needs no Google identity of its own: every model call and every tool call goes through those two gateways.
# This project adds only the audit trail of namespace n8n in BigQuery.
terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.30, < 8"
    }
  }
}

provider "google" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}

variable "project_id" { type = string }
variable "region" {
  type    = string
  default = "us-central1"
}
variable "domain" { type = string }
variable "github_repo" { type = string }

resource "google_logging_project_sink" "n8n" {
  name                   = "n8n-executions"
  destination            = "bigquery.googleapis.com/projects/${var.project_id}/datasets/audit"
  filter                 = "resource.type=\"k8s_container\" AND resource.labels.namespace_name=\"n8n\""
  unique_writer_identity = true
  bigquery_options {
    use_partitioned_tables = true
  }
}

resource "google_bigquery_dataset_iam_member" "sink_writer" {
  dataset_id = "audit"
  role       = "roles/bigquery.dataEditor"
  member     = google_logging_project_sink.n8n.writer_identity
}

output "sink_writer" { value = google_logging_project_sink.n8n.writer_identity }
