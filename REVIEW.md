# What a review looks for

The standard for every code review here: the automatic one on each pull request (`.github/workflows/claude-review.yml`), one
session checking another's, and `/code-review`. `AGENTS.md`, `docs/spec/` and `docs/decisions.md` have the project's rules;
this page says which breaches count.

## Report

Real defects only, each with the input or state that breaks it:

- **One customer seeing another's data:** a query outside `tenant_tx`; a tenant taken from the request instead of the verified
  key or session; a new tenant table without `tenant_id`, composite keys and a `tenant_isolation` policy; a runtime role
  (`vv_app`, `vv_worker`) that owns a table or gets `BYPASSRLS`; a definer function that returns more than its lookup needs.
  Always P1.
- **A decision nobody can defend:** an approval while a mandatory check has not passed; a result taken from a callback's body
  instead of fetched from the provider; a provider outage or a poor picture counted as a failed identity; an edited policy
  version or decision instead of a new revision; a second reviewer who is the first.
- **Personal data:** a name, address, code, token, document number or picture in a log, an error, an export or a webhook; a log
  field outside `ALLOWED_FIELDS`; evidence shown without a role, a reason, an assignment and a receipt; a deletion that
  leaves something behind, or skips a legal hold or its tombstone.
- **The mock taken for real:** the DummyProvider, `ZZ`, `/console/dev-login`, `/dev/*` or a development key reachable when
  `VV_ENV` is staging or production; words that call any of it real verification, or claim a certificate, a legal clearance or
  a right-to-work check.
- **Security:** a secret in code or a log; a link or code that can be used twice, by another browser or after its time; a
  changing request without its CSRF check; a key with more rights than the role that made it; a webhook that can reach a
  private address, follow a redirect or skip its signature.
- **Money:** a charge taken twice, for an unsupported country, or for a session that never ran; usage that cannot be traced to
  a ledger line; a price shown as agreed (prices here are a hypothesis).
- **Repeats and races:** the same `Idempotency-Key` with another body accepted; two reviewers holding one case; a retry or a
  late callback that changes a finished session.
- **Live database changes:** an edited migration (they are forward-only and checksummed), one that is not safe on a table with
  rows, or that the code already deployed cannot run beside.
- **The public contract:** a change to `docs/spec/contracts` or a response that breaks a client already using it, or
  `packages/verify-client` left behind.
- **Screens:** more than a short heading and one short line; no way to the alternative route; not usable by keyboard and
  screen reader, or at 320 px.
- **Records:** a task marked done in `delivery/status.json` without evidence; a planning document's status edited.
- **Tests:** one that would not catch the bug the change fixes, that runs as the database owner where the runtime role
  matters, or that depends on another test's data or the time of day.

Not style, naming, praise or a retelling of the diff. A finding you cannot give a failing case for is a question.

## Severity

- **P1**, must be fixed before the merge: a wrong result, lost data, a security gap, or a broken rule above.
- **P2**, should be fixed: real, but limited in reach.

## Not reviewed

Made by a tool, checked by its own test, or for reference only. The review lists what it left out.

- `**/package-lock.json`
- `**/uv.lock`
- `docs/evidence/recovery/**`
- `docs/spec/MANIFEST.json`
- `docs/spec/VALIDATION_REPORT.json`
- `**/*.svg`
