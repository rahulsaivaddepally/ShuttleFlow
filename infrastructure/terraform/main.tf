# Main composition file for TransitNexus AWS infrastructure.
# Resources are split by domain across vpc.tf, iam.tf, eks.tf, and ecr.tf.

locals {
  name_prefix = "${var.project_name}-${var.environment}"

  ecr_repositories = [
    "transitnexus-organization-identity-service",
    "transitnexus-fleet-service",
    "transitnexus-route-service",
    "transitnexus-schedule-service",
    "transitnexus-journey-service",
    "transitnexus-operations-service",
    "transitnexus-notification-service",
    "transitnexus-analytics-ai-service",
  ]
}
