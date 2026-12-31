# Integration guide

How a customer app uses Vitalos Verify without webhooks. The contract is `docs/spec/contracts/openapi.json` (1.3.0).

**Everything here runs on synthetic data.** The only provider is a mock, the only country is `ZZ`, and nothing is deployed. No outcome below says anything about a real person or document.

## 1. Set up once

| What | How |
|---|---|
| Key for the app | Scopes `sessions:create` and `sessions:read` |
| Key for setting up | Scope `return_addresses:manage`. Keep it out of the app |
| Way back | `POST /v1/return-addresses` |

```http
POST /v1/return-addresses
{"url": "https://app.example.com/welcome", "name": "Example"}

201 {"id": "ret_…", "url": "https://app.example.com/welcome", "name": "Example", "created_at": "2026-12-31T10:00:00Z"}
```

The address is https, without user name, query or fragment. `http://localhost` works in development only. `GET` lists them; `DELETE /v1/return-addresses/{id}` stops offering one.

## 2. Create a verification

```http
POST /v1/verifications
Authorization: Bearer <key>
Idempotency-Key: <8 to 128 characters, one per person and try>

{
  "external_reference": "person-123",
  "policy_id": "adult_identity",
  "policy_version": 1,
  "country": "ZZ",
  "document_type": "passport",
  "expected_date_of_birth": "1990-01-01",
  "minimum_age": 18,
  "return_url": "https://app.example.com/welcome"
}
```

- `document_type`: `passport`, `driving_licence` or `identity_card`.
- `expected_date_of_birth`: required by `adult_identity`, optional elsewhere. It must be the date of someone aged 18 or over. It never comes back in an answer.
- `minimum_age`: optional, 18 to 99. It can raise the policy's age, not lower it. `adult_identity` already asks for 18.
- `return_url`: optional, exactly as registered.
- `external_reference`: use your own opaque ID, not a name or an email address.

The answer is `201`:

```json
{
  "session": {
    "id": "ver_…", "external_reference": "person-123", "state": "created", "revision": 1,
    "policy_id": "adult_identity", "policy_version": 1,
    "created_at": "2026-12-31T10:00:00Z", "expires_at": "2027-01-03T10:00:00Z",
    "decision": null,
    "checks": [{"id": "chk_pending_government_id", "type": "government_id", "result": "not_run", "reasons": ["evidence.missing"]}]
  },
  "hosted_url": "https://…/v/<one-use token>"
}
```

`checks` lists every required check; the example is shortened. Send the person to `hosted_url`. It opens once and appears only in this answer.

## 3. Ask for the result

`GET /v1/verifications/{id}` returns the `session` object above. A key with only `sessions:read` is enough, and webhooks are not needed.

| State | Meaning | Ask again after |
|---|---|---|
| `created`, `in_progress` | The person has not finished | 30 s |
| `processing` | Being checked | 5 s |
| `action_required` | The person must try again; offer a fresh link (section 4) | 30 s |
| `review_required` | A person must decide | 5 min |
| `error` | The supplier does not answer, or had a technical problem. Not a failed check. It is asked again every 15 minutes until `expires_at` | 5 min |
| `approved`, `declined` | Decided; `decision` says how and why | stop |
| `expired`, `cancelled` | Not decided | stop |

- Return visit: when the person comes back to your address, ask the API. The address says nothing about the result.
- `revision` rises with every change of state.
- Limit: 600 requests a minute per key. Every answer has `RateLimit-Limit`, `RateLimit-Remaining` and `RateLimit-Reset` (seconds). Above the limit: `429` with `Retry-After` in seconds.
- Creating a verification also counts against a monthly cap. When it is reached: `429` with the code `quota.monthly_cap_reached`, and `Retry-After` until the next month.

### The two extra checks

| Check | `pass` = yes | `fail` = no | `inconclusive`, `not_run` = not known |
|---|---|---|---|
| `date_of_birth_match` | `date_of_birth.matches` | `date_of_birth.mismatch` | `date_of_birth.not_known` |
| `minimum_age` | `age.minimum_reached` | `age.below_minimum` | `age.not_known` |

Before a document was checked, the reason is `evidence.missing`. "No" and "not known" lead to `review_required`, never to an automatic refusal. `minimum_age` reads an identity document; it is not age assurance.

### Check by hand

With `"policy_id": "adult_identity_by_hand"`, a person checks the photos instead of a supplier. The request stays the same, and so do `date_of_birth_match` and `minimum_age`.

- The applicant takes photos in the page: the document flat, the same side tilted, the back (except for a passport) and their face. Two of them ask for something that changes every time, such as a number on paper. There is no upload from the gallery.
- The verification always goes to `review_required`. A reviewer opens every photo and answers each question; one reviewer is enough. Only six times "yes" can be approved.
- The other four checks have their own names, because they are a person's opinion: `document_looks_genuine`, `document_not_expired`, `same_face`, `photos_as_asked`. Every answer carries `"made_by": "person"`.
- Expect hours or days, not seconds: ask every 5 minutes at most.
- If nobody answers within 30 days, the photos are erased and the verification ends as `expired`, without a charge.

**What it can't do.** It doesn't reliably spot a good forgery, a photo of a photo, an old photo or a borrowed document. A browser can't prove when a photo was taken. It has no liveness check. Don't treat it as equal to `adult_identity`.

**It is off outside development**, and only made-up documents are allowed.

## 4. A fresh link

```http
POST /v1/verifications/{id}/links
Idempotency-Key: <new key>

201 {"session": {…}, "hosted_url": "https://…"}
```

For `created`, `in_progress`, `action_required` and most `expired` verifications. The old link stops working, and a page that was opened with it asks for the new one. A verification is charged at most once.

| 409 code | What to do |
|---|---|
| `link_not_available` | Nothing is expected from the person now |
| `check_already_submitted` | Expired after a check was submitted: create a new verification |
| `retry_limit_reached` | Use your alternative route |
| `link_limit_reached` | 10 links or 14 days reached: create a new verification |
| `subject_deletion_pending` | A deletion was requested for this person |

## 5. Try each outcome

In development the capture page offers these outcomes. The synthetic document always shows **1990-01-01**, so send that date to get a match.

| Scenario | Result with `adult_identity` |
|---|---|
| `all_pass` | `approved` |
| `document_expired` | `action_required`; the third time `declined` |
| `low_quality` | `action_required`; the third time `review_required` |
| `wrong_date_of_birth` | `review_required`, `date_of_birth.mismatch` |
| `under_18` | `review_required`, `age.below_minimum` and `date_of_birth.mismatch` |
| `date_of_birth_unreadable` | `review_required`, both not known |
| `face_no_match`, `liveness_inconclusive`, `liveness_fail`, `liveness_attack`, `authenticity_failed`, `liveness_missing` | `review_required` |
| `provider_error` | `error`, and it stays there: the mock never recovers |
| `provider_outage` | `processing` for about 13 minutes, then `error` |
| No capture before `expires_at` (72 hours) | `expired` |

Without a browser, in development only:

```bash
curl -c jar -X POST $API/applicant/exchange -H 'Content-Type: application/json' -d '{"token":"<last part of hosted_url>"}'
curl -b jar -X POST $API/applicant/notice -H 'Content-Type: application/json' -d '{"notice_version":"notice-synthetic-1"}'
curl -b jar -X POST $API/applicant/attempts     # gives attempt_id and capture_token
curl -X POST $API/dummy-provider/capture -H 'Content-Type: application/json' -d '{"capture_token":"…","scenario":"all_pass"}'
curl -b jar -X POST $API/applicant/attempts/<attempt_id>/submitted
```

## 6. TypeScript client

`packages/verify-client` has two entry points with the same names:

- `@vitalos/verify-client/web`: Cloudflare Workers and other runtimes, with only `fetch` and Web Crypto. `sign` and `verifyWebhook` return promises.
- `@vitalos/verify-client`: Node. Unchanged for existing users.

```ts
import { dateOfBirthMatches, pollAfterSeconds, VerifyClient } from "@vitalos/verify-client/web";

const verify = new VerifyClient(env.VERIFY_URL, env.VERIFY_API_KEY);
const { session, hosted_url } = await verify.createVerification("person-123", {
  policyId: "adult_identity", policyVersion: 1, country: "ZZ", documentType: "passport",
  expectedDateOfBirth: "1990-01-01", returnUrl: "https://app.example.com/welcome",
}, idempotencyKey);

const now = await verify.getVerification(session.id);
dateOfBirthMatches(now).answer; // "yes", "no", "not_known" or "not_asked"
pollAfterSeconds(now.state);    // seconds, or null when finished
```

Errors are `VerifyApiError` with `status`, `code`, `requestId` and `retryAfterSeconds`.
