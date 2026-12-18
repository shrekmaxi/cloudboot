# Task20 PR formatting exercise.
variable "bucket_name" {
  type = string
  validation {
    condition     = can(regex("^devops-task20-940185739929-[a-f0-9]{8}$", var.bucket_name))
    error_message = "Use only the dedicated Task20 bucket."
  }
}

variable "source_commit" {
  type = string
  validation {
    condition     = can(regex("^[a-f0-9]{40}$", var.source_commit))
    error_message = "Use a full reviewed Git commit SHA."
  }
}

variable "plan_only" {
  type    = bool
  default = true
}

resource "google_storage_bucket_object" "release" {
  bucket       = var.bucket_name
  name         = "releases/task20/release.json"
  content_type = "application/json"
  content = jsonencode({
    exercise      = "task20"
    environment   = "approval-lab"
    source_commit = var.source_commit
    synthetic     = true
  })
}

output "release" {
  value = {
    bucket        = var.bucket_name
    object_name   = google_storage_bucket_object.release.name
    source_commit = var.source_commit
    plan_only     = var.plan_only
  }
}
