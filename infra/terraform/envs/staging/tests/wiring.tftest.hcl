# Offline: every AWS call is mocked. Checks which task gets which secret and right. No account, no credentials.
mock_provider "aws" {
  mock_data "aws_caller_identity" { defaults = { account_id = "000000000000" } }
  mock_data "aws_region" { defaults = { name = "eu-west-2" } }
  mock_data "aws_iam_policy_document" { defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" } }
  mock_resource "aws_secretsmanager_secret" { defaults = { arn = "arn:aws:secretsmanager:eu-west-2:000000000000:secret:vv/staging/x" } }
  mock_resource "aws_iam_role" { defaults = { arn = "arn:aws:iam::000000000000:role/x" } }
  mock_resource "aws_kms_key" { defaults = { arn = "arn:aws:kms:eu-west-2:000000000000:key/x" } }
  mock_resource "aws_lb" { defaults = { arn = "arn:aws:elasticloadbalancing:eu-west-2:000000000000:loadbalancer/app/x/1" } }
  mock_resource "aws_lb_target_group" { defaults = { arn = "arn:aws:elasticloadbalancing:eu-west-2:000000000000:targetgroup/x/1" } }
  mock_resource "aws_lb_listener" { defaults = { arn = "arn:aws:elasticloadbalancing:eu-west-2:000000000000:listener/app/x/1/1" } }
  mock_resource "aws_cloudwatch_log_group" { defaults = { arn = "arn:aws:logs:eu-west-2:000000000000:log-group:x" } }
  mock_resource "aws_sqs_queue" { defaults = { arn = "arn:aws:sqs:eu-west-2:000000000000:x" } }
  mock_resource "aws_ecs_task_definition" { defaults = { arn = "arn:aws:ecs:eu-west-2:000000000000:task-definition/x:1" } }
  mock_resource "aws_db_instance" {
    defaults = { address = "db.example", master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:eu-west-2:000000000000:secret:rds" }] }
  }
}

variables {
  account_id        = "000000000000"
  certificate_arn   = "arn:aws:acm:eu-west-2:000000000000:certificate/x"
  api_image         = "example/api@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  web_image         = "example/web@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  host_name         = "verify.example"
  email_domain      = "verify.example"
  email_from        = "no-reply@verify.example"
  monthly_limit_usd = 1
  alert_emails      = ["alerts@verify.example"]
  alarm_topic_arn   = "arn:aws:sns:eu-west-2:000000000000:x"
}

run "wiring" {
  command = apply # against the mocks only

  assert {
    condition = jsonencode(module.compute.secret_names) == jsonencode({
      api     = ["VV_APP_DSN", "VV_DATA_KEY", "VV_HMAC_PEPPER", "VV_OIDC_CLIENT_ID", "VV_OIDC_CLIENT_SECRET"]
      worker  = ["VV_DATA_KEY", "VV_HMAC_PEPPER", "VV_WORKER_DSN"]
      web     = []
      release = ["PGPASSWORD", "VV_APP_DSN", "VV_WORKER_DSN"]
    })
    error_message = "A task has a secret it does not need, or misses one."
  }
  assert {
    condition     = jsonencode(module.compute.runtime_rights) == jsonencode(["api", "worker"])
    error_message = "The web and release tasks need no AWS rights."
  }
  assert {
    condition     = jsonencode(module.compute.desired_counts) == jsonencode({ api = 0, worker = 0, web = 0 })
    error_message = "Nothing may start by default."
  }
}

run "tasks_need_a_way_out" {
  command = plan
  variables { desired_count = 1 }
  expect_failures = [var.desired_count]
}

run "images_by_digest" {
  command = plan
  variables { api_image = "example/api:latest" }
  expect_failures = [var.api_image]
}
