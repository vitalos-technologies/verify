# Empty secret containers. The owner enters each value in Secrets Manager (docs/infrastructure/aws-setup.md §8);
# Terraform never sees a value, so none can end up in the state file or a plan.
variable "name_prefix" {
  type        = string
  description = "For example vv/staging."
}

locals {
  names = ["VV_APP_DSN", "VV_WORKER_DSN", "VV_DATA_KEY", "VV_HMAC_PEPPER", "VV_OIDC_CLIENT_ID", "VV_OIDC_CLIENT_SECRET"]
}

resource "aws_secretsmanager_secret" "this" {
  for_each                = toset(local.names)
  name                    = "${var.name_prefix}/${each.key}"
  recovery_window_in_days = 30
}

output "arns" { value = { for k, s in aws_secretsmanager_secret.this : k => s.arn } }
