# Infrastructure (Terraform) — not applied

Design from `docs/spec/14_infrastructure_and_delivery.md`: AWS eu-west-2, separate accounts per environment, private RDS PostgreSQL, KMS-encrypted private evidence bucket, SQS with DLQs, ECS Fargate API/worker, CloudWatch, budget alarms at 50/80/100%.

**Status:** code only. Nothing has been planned or applied; no AWS account is bound and no spend is approved (M02-T04 blocked on owner). CI runs `terraform fmt -check`, `validate` and `test` (mocked provider) with no credentials.

To use later (owner action): create the AWS accounts, a state bucket + lock table, then
`terraform -chdir=envs/staging init -backend-config=backend.hcl` and review `plan` before any `apply`.

First start of an environment, after the owner has done `docs/infrastructure/aws-setup.md`:

1. Apply with `desired_count = 0`. This makes the empty secrets and the image repositories; no task runs.
2. The owner enters the secret values (aws-setup §8). Terraform never sees them.
3. Push both images (`services/api/Dockerfile`, `apps/web/Dockerfile`) and set `api_image` and `web_image` by digest.
4. Apply with `enable_nat = true`. The NAT gateway is paid by the hour.
5. Run the release task once: `aws ecs run-task` with the `release_task` output, in the private subnets. It migrates the database and sets the runtime logins. Repeat it for every release, before the new version starts.
6. Apply with `desired_count = 1`, then run `vv-security-smoke`.

Staging has no identity provider until a supplier is contracted, so it refuses every verification with 422. That is intended.

Guard rails encoded here: public access blocked on evidence, deny non-TLS, no public DB, encrypted storage/queues/logs, deletion protection on, 35-day backups, no cross-region evidence replication, region pinned to eu-west-2.
