---
name: verify
description: Prove that a change works by using it, not only by its unit tests. Use before you call any change done, commit it, mark a pull request ready or tell someone it's fixed; also when asked to check, try out, test end to end or take screenshots.
---

# Verify

(The way of checking a change, not the product of the same name.) Tests say the code does what you wrote. This says it does
what was asked. Do it after the last edit, on the thing itself.

1. **Say what would prove it**, in one line, before you run anything. Take it from the request, not from your diff.
2. **Start the database** (made-up data only; no account or key needed): `docker compose up -d postgres`. It takes port 5432
   and makes the databases `vv_dev`, `vv_test` and `vv_e2e`. You also need `uv`, Node 22 and `psql`.
3. **Take the pictures.** One command starts its own API, worker and web app on `vv_e2e`, walks an applicant and a reviewer
   through every screen, checks accessibility and saves 16 pictures:

   ```bash
   cd apps/web && npm ci && npm run build:e2e
   mkdir -p /tmp/verify-shots && SCREENS_DIR=/tmp/verify-shots npx playwright test screens console
   ```

   `10-console-list.png` is taken while the list still loads; `13` shows it filled.
   In a Claude session the first `next build` of a checkout can finish and still exit with 1 and a reminder from Next.js: run
   the same command again.
4. **Or use it by hand,** two terminals:

   ```bash
   sed 's#^VV_HOSTED_BASE_URL=.*#VV_HOSTED_BASE_URL=http://localhost:3000#' .env.example > .env
   VV_DEV_EXPOSE_CODES=1 ./scripts/dev.sh --seed          # prints the organisation's ID and an API key
   cd apps/web && VV_ENABLE_DUMMY_PROVIDER=1 NEXT_PUBLIC_DEV_LOGIN=1 npm run dev
   ```

   - **Applicant:** create a check with the `curl` in `README.md`, open its `hosted_url`, and read the emailed code at
     `http://localhost:8000/dev/last-contact-code`. **Use camera**, then pick an outcome: all pass, blurry, liveness unclear,
     face mismatch, expired document, outage. A link opens once: create another check (and key) for another try.
   - **Reviewer:** `http://localhost:3000/app/login` with the organisation's ID and `email|owner@synthetic.example`.
   - **Vitalos staff:** `/platform-login` with `platform-admin@synthetic.example`.
   - **A full console:** in `services/api` with `.env` loaded (`set -a; . ../../.env; set +a`), `uv run vv-admin seed-demo` adds
     an organisation with 14 cases in every state.

   `npm run dev` writes `apps/web/AGENTS.md` and changes `next-env.d.ts`: leave both out of your commit. Delete `.env` when done.
5. **Use the part you changed:**

   | You changed | Do this |
   | --- | --- |
   | A screen | step 3, open the pictures, and the same screen at 320 px. The owner wants the new pictures: send them |
   | A rule or an outcome | that outcome as an applicant, then the case, its reasons and its timeline as a reviewer |
   | The API | the call itself with `curl`: once right, once with the same `Idempotency-Key`, once with `"country":"GB"` (422, nothing charged) |
   | Who may see what | ask for the first organisation's case with the second one's key: it must answer 404 |
   | Webhooks | `uv run pytest tests/test_at11_webhooks.py`; by hand it only sends to a public HTTPS address, so don't |
   | Deletion or evidence | delete the applicant through the API, then look for them in the console, the export and `services/api/.evidence-local` |
   | A migration | `uv run vv-admin migrate` on a fresh database and on one with the demo organisation, then again: it must say `"applied": []` |
   | The client package | `npm test` in `packages/verify-client` |
   | Terraform | CI's `terraform` job: format, validate and the policy check. Never plan or apply from here |
   | A workflow | a pull request that touches it runs it; read the job's log to the end, not its tick |

6. **Try to break it once:** the empty case, a very long reference, a provider outage, another role (an auditor, a revoked
   member), a second click, a link that has expired.
7. **Compare with step 1.** Look at the picture or the output yourself. A clean exit isn't proof, and neither is a page you
   didn't open.
8. **If it's wrong,** fix it and start again at step 3.

Before every commit, in `services/api`: `uv run ruff check src tests` and `uv run pytest`.

Write in the pull request what you ran and what you saw, and name what you couldn't check here and who can: real devices,
screen readers and a real supplier can't be. Never use a real person's document, face or address.
