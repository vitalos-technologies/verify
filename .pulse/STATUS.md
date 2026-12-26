---
pulse: status/1
project: verify
name: Vitalos Verify
repo: vitalos-technologies/verify
visibility: public
stage: In build
health: amber
progress: 38
updated: 2026-12-03
updated_by: session_014KmrfhRyfdteGacqAV7Cdz (engineering); owner approvals of 3 Dec worked through
---

# Vitalos Verify: status

## Summary
Vitalos Verify is a multi-tenant identity-verification platform, sold on its own and used by Vitalos Workforce through the same public API. It is a pre-pilot prototype on synthetic data: tenancy, applicant journey, review console, deletion, sealed evidence and a usage ledger exist, the only provider is a mock, and nothing is deployed.

## Now
- Owner approved all open owner items on 3 Dec 2026. Pilot cost cap approved (M00-T04 closed). Everything around the owner's steps is prepared; the ordered list is docs/owner-actions.md.
- main branch created; owner switches the default branch and enables protection.

## Next
- Engineering: tombstone bucket module and ECS task secret wiring before the first staging apply; SES mailer
- Build the real supplier adapter once sandbox access exists
- Manual accessibility testing on real devices and screen readers
- Other follow-ups: tracked privately on Pulse.

## Needs Temitope
- The steps in docs/owner-actions.md (branch protection, AWS, SES, Google OAuth, DPIA, security test, interviews, supplier requests, Workforce secrets). Details tracked privately on Pulse.

## Blockers
- Tracked privately on Pulse (this repository is public).

## Links
