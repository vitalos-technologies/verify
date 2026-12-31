# ECS Fargate API, worker and web, plus the one-off release task (migrations and runtime logins). Images by
# immutable digest. Every task has its own roles.
variable "name" { type = string }
variable "vpc_id" { type = string }
variable "private_subnet_ids" { type = list(string) }
variable "public_subnet_ids" { type = list(string) }
variable "certificate_arn" { type = string }
variable "api_image" { type = string }
variable "web_image" { type = string }
variable "evidence_bucket_arn" { type = string }
variable "evidence_kms_key_arn" { type = string }
variable "evidence_bucket_name" { type = string }
variable "tombstone_bucket_arn" { type = string }
variable "tombstone_bucket_name" { type = string }
variable "queue_arns" { type = list(string) }
variable "secret_arns" {
  type        = map(string)
  description = "Secret name to ARN (modules/secrets)."
}
variable "environment" {
  type = string
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "Only staging or production: the mock provider and development routes stay off."
  }
}
variable "photo_upload" {
  type        = bool
  default     = false
  description = "Check by hand: lets the API store photos. Stays off until the owner has decided (IMP-35)."
}
variable "host_name" { type = string }
variable "email_from" { type = string }
variable "ses_identity_arn" { type = string }
variable "vpc_cidr" { type = string }
variable "database_endpoint" { type = string }
variable "database_master_secret_arn" { type = string }
variable "desired_count" {
  type        = number
  description = "0 until the secrets hold values and the release task has run once."
}
variable "log_group_names" { type = map(string) }

resource "aws_ecs_cluster" "this" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_security_group" "alb" {
  name   = "${var.name}-alb"
  vpc_id = var.vpc_id
  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "app" {
  name   = "${var.name}-app"
  vpc_id = var.vpc_id
  ingress {
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }
  ingress {
    from_port       = 3000
    to_port         = 3000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_lb" "this" {
  name                       = var.name
  load_balancer_type         = "application"
  subnets                    = var.public_subnet_ids
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
  enable_deletion_protection = true
}

resource "aws_lb_target_group" "api" {
  name        = "${var.name}-api"
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = var.vpc_id
  health_check { path = "/healthz" }
}

resource "aws_lb_target_group" "web" {
  name        = "${var.name}-web"
  port        = 3000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = var.vpc_id
  health_check { path = "/" }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web.arn
  }
}

resource "aws_lb_listener_rule" "api" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 10
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
  condition {
    path_pattern { values = ["/v1/*", "/callbacks/*", "/healthz"] }
  }
}

# Browser calls go to the API on the same host name, so its cookies stay first-party and HttpOnly.
resource "aws_lb_listener_rule" "browser_api" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 20
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
  condition {
    path_pattern { values = ["/applicant/*", "/console/*", "/platform/*"] }
  }
}

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

locals {
  bucket_config = {
    VV_EVIDENCE_BUCKET     = var.evidence_bucket_name
    VV_EVIDENCE_KMS_KEY_ID = var.evidence_kms_key_arn
  }
  database_url = "${var.database_endpoint}:5432/verify?sslmode=require"

  # Each task gets only the settings, secrets and rights it uses. `release` runs once per release and is the only
  # one that can act as the database owner (IMP-08).
  tasks = {
    api = {
      image   = var.api_image, command = ["vv-api"], port = 8000
      secrets = { for k in ["VV_APP_DSN", "VV_DATA_KEY", "VV_HMAC_PEPPER", "VV_OIDC_CLIENT_ID", "VV_OIDC_CLIENT_SECRET"] : k => var.secret_arns[k] }
      config = merge(local.bucket_config, {
        VV_ENV              = var.environment
        VV_HOSTED_BASE_URL  = "https://${var.host_name}"
        VV_CONSOLE_BASE_URL = "https://${var.host_name}"
        VV_OIDC_ISSUER      = "https://accounts.google.com"
        VV_EMAIL_FROM       = var.email_from
        FORWARDED_ALLOW_IPS = var.vpc_cidr # trust the caller's address only from our own load balancer
      })
      statements = [
        { Effect = "Allow", Action = var.photo_upload ? ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"] : ["s3:GetObject"], Resource = "${var.evidence_bucket_arn}/*" },
        { Effect = "Allow", Action = var.photo_upload ? ["kms:Decrypt", "kms:GenerateDataKey"] : ["kms:Decrypt"], Resource = var.evidence_kms_key_arn },
        { Effect = "Allow", Action = ["ses:SendEmail"], Resource = var.ses_identity_arn, Condition = { StringEquals = { "ses:FromAddress" = var.email_from } } },
      ]
    }
    worker = {
      image   = var.api_image, command = ["vv-worker"], port = null
      secrets = { for k in ["VV_WORKER_DSN", "VV_DATA_KEY", "VV_HMAC_PEPPER"] : k => var.secret_arns[k] }
      config  = merge(local.bucket_config, { VV_ENV = var.environment, VV_TOMBSTONE_BUCKET = var.tombstone_bucket_name })
      statements = [
        { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], Resource = "${var.evidence_bucket_arn}/*" },
        { Effect = "Allow", Action = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey"], Resource = var.evidence_kms_key_arn },
        { Effect = "Allow", Action = ["s3:PutObject", "s3:GetObject"], Resource = "${var.tombstone_bucket_arn}/tombstones/*" },
        { Effect = "Allow", Action = ["s3:ListBucket"], Resource = var.tombstone_bucket_arn },
        { Effect = "Allow", Action = ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility", "sqs:GetQueueAttributes"], Resource = var.queue_arns },
      ]
    }
    web = {
      image      = var.web_image, command = null, port = 3000
      secrets    = {}
      config     = {}
      statements = []
    }
    release = {
      image = var.api_image, command = ["vv-admin", "release"], port = null
      secrets = {
        VV_APP_DSN    = var.secret_arns["VV_APP_DSN"]
        VV_WORKER_DSN = var.secret_arns["VV_WORKER_DSN"]
        PGPASSWORD    = "${var.database_master_secret_arn}:password::" # RDS rotates it; read at each start
      }
      config     = { VV_ENV = var.environment, VV_OWNER_DSN = "postgresql://vv_owner@${local.database_url}" }
      statements = []
    }
  }
  secret_resources = {
    for k, t in local.tasks : k => [for name, arn in t.secrets : name == "PGPASSWORD" ? var.database_master_secret_arn : arn]
  }
  services = {
    api    = { port = 8000, tg = aws_lb_target_group.api.arn }
    worker = { port = null, tg = null }
    web    = { port = 3000, tg = aws_lb_target_group.web.arn }
  }
}

# Starts the container: pulls the image, writes logs and reads this task's secrets only.
resource "aws_iam_role" "execution" {
  for_each           = local.tasks
  name               = "${var.name}-${each.key}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  for_each   = local.tasks
  role       = aws_iam_role.execution[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  for_each = { for k, r in local.secret_resources : k => r if length(r) > 0 }
  role     = aws_iam_role.execution[each.key].id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = each.value }]
  })
}

# What the running code may do.
resource "aws_iam_role" "runtime" {
  for_each           = local.tasks
  name               = "${var.name}-${each.key}-runtime"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "runtime" {
  for_each = { for k, t in local.tasks : k => t.statements if length(t.statements) > 0 }
  role     = aws_iam_role.runtime[each.key].id
  policy   = jsonencode({ Version = "2012-10-17", Statement = each.value })
}

resource "aws_ecs_task_definition" "this" {
  for_each                 = local.tasks
  family                   = "${var.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = aws_iam_role.runtime[each.key].arn
  container_definitions = jsonencode([merge(each.value.command == null ? {} : { command = each.value.command }, {
    name                   = each.key
    image                  = each.value.image
    essential              = true
    readonlyRootFilesystem = true
    portMappings           = each.value.port == null ? [] : [{ containerPort = each.value.port }]
    environment            = [for k, v in each.value.config : { name = k, value = v }]
    secrets                = [for k, arn in each.value.secrets : { name = k, valueFrom = arn }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = var.log_group_names[each.key]
        awslogs-region        = "eu-west-2"
        awslogs-stream-prefix = each.key
      }
    }
  })])
}

resource "aws_ecs_service" "this" {
  for_each        = local.services
  name            = each.key
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.this[each.key].arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = var.private_subnet_ids
    security_groups  = [aws_security_group.app.id]
    assign_public_ip = false
  }
  dynamic "load_balancer" {
    for_each = each.value.tg == null ? [] : [1]
    content {
      target_group_arn = each.value.tg
      container_name   = each.key
      container_port   = each.value.port
    }
  }
}

output "app_security_group_id" { value = aws_security_group.app.id }
output "alb_dns_name" { value = aws_lb.this.dns_name }
output "cluster_name" { value = aws_ecs_cluster.this.name }
output "release_task_family" { value = aws_ecs_task_definition.this["release"].family }

# Names and counts only, for envs/*/tests.
output "secret_names" { value = { for k, t in local.tasks : k => sort(keys(t.secrets)) } }
output "runtime_rights" { value = sort(keys(aws_iam_role_policy.runtime)) }
output "desired_counts" { value = { for k, s in aws_ecs_service.this : k => s.desired_count } }
