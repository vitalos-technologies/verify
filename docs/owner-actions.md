# Owner actions: approved 3 Dec 2026

Temitope approved every open owner item on 3 Dec 2026. This page lists, in order, what only Temitope can do: a sign-in, a setting, a payment or contact with someone outside Vitalos. Agents have prepared everything around each step. Only Temitope makes payments. The £750 a month cap is a ceiling on what Temitope pays, not a budget an agent may spend.

Tick each box here when done, or tell any agent and it will.

## A first pilot for about ten people, checked by hand (31 Dec 2026)

One small server in London and one reviewer. No supplier, no email service and no separate AWS accounts. Do the steps in this order; each one stands on its own.

- [ ] **1. AWS account.** Open <https://aws.amazon.com> → **Create an AWS Account**. You enter the card. Then sign in, open your name at the top right → **Security credentials** → **Assign MFA device**, and add your phone.
- [ ] **2. Warning on cost.** Open <https://console.aws.amazon.com/billing/home#/budgets> → **Create budget** → **Use a template** → **Monthly cost budget**. Enter your limit and your email address.
- [ ] **3. Google sign-in for the console.** Open <https://console.cloud.google.com/auth/clients> → create the project `vitalos-verify` → **Create client** → **Web application**. Redirect address: `https://<your address for Verify>/console/oidc/callback`. Keep the ID and the secret in your password manager; you enter them on the server later. Never paste them into a chat.
- [ ] **4. Data protection.** Check the register entry at <https://www.gov.uk/data-protection-register-notify-ico-personal-data>. Fill in rows 1 to 3 of "Blanks for the owner" in `docs/compliance/DPIA.md`. Then ask a privacy adviser about the points under "Check by hand" in the same file.
- [ ] **5. The reviewer.** Read <https://www.gov.uk/government/publications/recognising-fraudulent-identity-documents>. GOV.UK's guidance also asks for training by a specialist, in false documents and in impostors, every three years. Decide who reviews and book it.
- [ ] **6. Security test.** Your rule of 3 Dec stands: an outside test before any real person's data. Say if a smaller test is enough for ten people.
- [ ] **7. The server, when an agent says that its package is ready.** Open <https://lightsail.aws.amazon.com/ls/webapp/create/instance>, region **London (eu-west-2)**, **Linux/Unix**, **OS Only**, **Ubuntu 24.04**, the plan with 2 GB. Name it `verify-pilot`. An agent then gives you the commands. Point your address for Verify to it at your DNS provider.
- [ ] **8. Your yes.** Only after steps 1 to 7: "switch on the check by hand for real people". Until then it stays off (IMP-35).

**What engineering still has to do before step 7:** the package for one server (web address with a certificate, database, daily encrypted copy, storage of photos on the server's own disk, and the switch for the check by hand). It is not built, because it depends on your choice of this size.

**Falls away for this size:** the supplier and its contract, the sender address (§3), the three AWS accounts and Terraform (§2), and the supplier requests (§7). They matter again when the pilot grows.

## 1. Branch protection (M02-T01), 5 minutes

`main` now exists at the same commit as the old default branch.

- [ ] GitHub → `vitalos-technologies/verify` → **Settings → General → Default branch** → switch to `main` → **Update**.
- [ ] **Settings → Branches → Add branch ruleset** (or **Add classic branch protection rule**), target `main`:
  - Require a pull request before merging; required approvals **1**; dismiss stale approvals when new commits are pushed.
  - Require status checks to pass: `spec-pack`, `api`, `web-e2e`, `verify-client`, `terraform`, and `images` once the branch `claude/verify-mvp` is merged.
  - Require conversation resolution before merging.
  - Block force pushes; restrict deletions.
  - Leave "Do not allow bypassing" off, so you can still merge as admin in an emergency.
- [ ] Then review and merge the open pull request from `claude/upbeat-goldberg-os2iiy` into `main`. Agents open pull requests into `main` from now on.

Agents cannot do this: the session proxy refuses repository-settings writes.

## 2. AWS accounts, 0.5 day, needs your sign-in and card

Follow `docs/infrastructure/aws-setup.md` §0–§7 in order. Summary:

- [ ] §1 Sign up at aws.amazon.com as the management account; you enter the payment card. Root MFA (passkey plus authenticator app).
- [ ] §2 Create the organisation, then the staging and production accounts.
- [ ] §3 Guard rails (region lock to eu-west-2, protect logging, AI opt-out).
- [ ] §4 IAM Identity Center: your day-to-day sign-in.
- [ ] §5 Budgets: set the monthly limit to the USD equivalent of £750 with alerts at 50/80/100%, plus the CloudTrail organisation trail.
- [ ] §6 Terraform state bucket and GitHub OIDC role per account, then set the two repository variables.
- [ ] Tell an agent the three account IDs (not secret). An agent then prepares the first plan for you to read; the order of the first start is in `infra/terraform/README.md`.

## 3. Amazon SES sender domain, needs AWS and DNS access

- [ ] `aws-setup.md` §7: create the SES identity for the sending domain (e.g. `verify.vitalos.co.uk`) in each environment account.
- [ ] At the DNS provider for vitalos.co.uk add the three DKIM CNAMEs, SPF and DMARC. This is a DNS change, so you make it.
- [ ] Choose the sender address (e.g. `no-reply@verify.vitalos.co.uk`) and record it in §7.
- [ ] Production only, later: request SES production access in the SES console (no charge).

## 4. Google OAuth client (console sign-in), needs your Google sign-in

Do this once the console host name is chosen (e.g. `staging.verify.vitalos.co.uk`).

- [ ] console.cloud.google.com → create project `vitalos-verify` (no billing needed for OAuth).
- [ ] **APIs & Services → OAuth consent screen**: user type Internal if only Vitalos staff will sign in, otherwise External. App name "Vitalos Verify", support email, logo optional. Scopes: `openid`, `email`, `profile`.
- [ ] **Credentials → Create credentials → OAuth client ID → Web application**, name `verify-staging`. Authorised redirect URI: `https://<console host>/console/oidc/callback`.
- [ ] Put the client ID and secret straight into AWS Secrets Manager as `vv/staging/VV_OIDC_CLIENT_ID` and `vv/staging/VV_OIDC_CLIENT_SECRET` (`aws-setup.md` §8). Never paste them into chat or docs.
- [ ] Repeat with a separate client for production.

## 5. DPIA, needs your company details and an adviser

- [ ] Fill the owner-only blanks 1–3 in `docs/compliance/DPIA.md` ("Blanks for the owner").
- [ ] Engage a privacy adviser to review Part A (you pay). Rows 4–10 follow as each dependency lands.
- [ ] No real identity data until Part A is filled and reviewed and the external security test is done.

## 6. External penetration test (M05-T03), you pay

- [ ] Request a quote from the recommended firm (on Pulse, project "verify" notes), sending `docs/compliance/security-test-brief.md`. Ask for a fixed price, named CREST-qualified testers and a sample report.
- [ ] Get a second quote from the fallback firm if the first is late or high.
- [ ] Book the window after staging is deployed and the real supplier sandbox is integrated. Pay the firm's invoice directly.

## 7. Buyer interviews and supplier RFIs, you send

- [ ] Interviews: invitation drafts are in `docs/commercial/interview-kit.md` §1a. Aim for 10, at least 3 operational reviewers. Notes stay private; use interview IDs in shared summaries.
- [ ] Supplier choice: refreshed on 31 Dec 2026; the current recommendation and a ready email are on Pulse. The older RFI drafts stay in `docs/procurement/rfi-email-drafts.md`: one email per supplier, from your mailbox. Fill your contact line and each supplier's contact first.
- [ ] Supplier agreement: send `docs/procurement/supplier-agreement-draft.md` to a solicitor for review before anyone signs (you pay).

## 8. Workforce: Verify secrets and webhook

- [ ] Review and merge vitalos-technologies/workforce#523 (Terraform wiring for the `VERIFY_*` secret, tracked in workforce#403).
- [ ] Once Verify is deployed: follow `infrastructure/workforce/README.md` "Applying" step 8 in the workforce repository (Verify API key, webhook endpoint, one Secrets Manager JSON, apply with `identity_checks_enabled = true`). Until Verify runs somewhere reachable there are no values to set.
