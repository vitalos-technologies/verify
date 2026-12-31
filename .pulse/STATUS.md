---
pulse: status/1
project: verify
name: Vitalos Verify
repo: vitalos-technologies/verify
visibility: public
stage: In build
health: amber
progress: 46
updated: 2026-12-31
updated_by: session_01LvRH7vvo3UbRGLcamfnpEG; pilot MVP build
---

# Vitalos Verify: status

## Summary
Vitalos Verify is a multi-tenant identity-verification platform, sold on its own and used by Vitalos Workforce through the same public API. It is a pre-pilot prototype on synthetic data: tenancy, applicant journey, review console, deletion, sealed evidence and a usage ledger exist, the only provider is a mock, and nothing is deployed.

## Now
- The parts of the pilot that need no contract, payment or real data are built and tested on synthetic data: date-of-birth and minimum-age checks, return address, fresh links, polling, a client for Workers, the remaining applicant screens, container images and deployment wiring.
- A check by hand, where a reviewer answers from photos, is built. It is off outside development.
- Work is on branch `claude/verify-mvp`. No pull request is open for it.

## Next
- Paused on 31 Dec 2026: nothing new is started until the Owner asks for it. The branch is complete and its checks are green.
- When it resumes: the steps for a first pilot (docs/owner-actions.md), then the package for one small server.
- Manual accessibility tests on real devices and screen readers.
- Other follow-ups: tracked privately on Pulse.

## Needs Temitope
- The steps in docs/owner-actions.md (branch protection, AWS, SES, Google OAuth, DPIA, security test, interviews, supplier requests, Workforce secrets). Details tracked privately on Pulse.

## Blockers
- Tracked privately on Pulse (this repository is public).

## Links
