// Shared by both entry points. Uses fetch and standard JavaScript only: no Node modules, no Web Crypto.

export type Envelope = {
  id: string; type: string; occurred_at: string; tenant_reference: string; resource_id: string;
  resource_version: number; data: { state: string; reason_codes: string[] };
};

export type Check = { id: string; type: string; result: string; reasons: string[]; provider_version?: string;
  /** "person" when a reviewer answered from photos; absent for a machine result. */
  made_by?: "person" };

export type Session = {
  id: string; external_reference: string; state: string; revision: number;
  decision: { revision: number; outcome: string; method: string; actor_type?: string; reason_codes?: string[]; decided_at?: string } | null;
  policy_id?: string; policy_version?: number; created_at?: string; expires_at?: string; checks?: Check[];
};

export type LinkResponse = { session: Session; hosted_url: string };
export type ReturnAddress = { id: string; url: string; name: string; created_at: string };
export type DocumentType = "passport" | "driving_licence" | "identity_card";

export type IdentityStatus = {
  verificationId: string;
  identity: "pending" | "verified" | "verified_alternative_method" | "not_verified" | "needs_review" | "retry_requested" | "expired";
  revision: number;
  note: "Identity check only. Not a right-to-work, qualification or background check.";
};

export class WebhookRejected extends Error {}

/** Any answer other than 2xx. The message stays "Verify API <status>", so it never repeats request data. */
export class VerifyApiError extends Error {
  readonly status: number;
  /** Stable code to act on, for example "check_already_submitted" or "rate_limited". */
  readonly code: string;
  readonly requestId: string | null;
  /** Seconds to wait, on 429. */
  readonly retryAfterSeconds: number | null;

  constructor(status: number, code: string, requestId: string | null, retryAfterSeconds: number | null) {
    super(`Verify API ${status}`);
    this.name = "VerifyApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

export function toIdentityStatus(s: Session): IdentityStatus {
  const base = { verificationId: s.id, revision: s.revision,
    note: "Identity check only. Not a right-to-work, qualification or background check." as const };
  switch (s.state) {
    case "approved":
      return { ...base, identity: s.decision?.method === "alternative_method" ? "verified_alternative_method" : "verified" };
    case "declined": return { ...base, identity: "not_verified" };
    case "review_required": return { ...base, identity: "needs_review" };
    case "action_required": return { ...base, identity: "retry_requested" };
    case "expired": case "cancelled": return { ...base, identity: "expired" };
    default: return { ...base, identity: "pending" };
  }
}

export type Answer = "yes" | "no" | "not_known" | "not_asked";

function answer(s: Session, type: string): { answer: Answer; reasons: string[] } {
  const check = s.checks?.find((c) => c.type === type);
  if (!check) return { answer: "not_asked", reasons: [] };
  return { answer: check.result === "pass" ? "yes" : check.result === "fail" ? "no" : "not_known", reasons: check.reasons };
}

/** Does the document show the date of birth you expected? A "no" is for a person to review, not a refusal. */
export const dateOfBirthMatches = (s: Session) => answer(s, "date_of_birth_match");
/** Is the person at least the minimum age, according to the document? */
export const minimumAgeReached = (s: Session) => answer(s, "minimum_age");

/** True when people, not a machine, gave the identity answers. Such a check includes no liveness. */
export const checkedByPerson = (s: Session): boolean => (s.checks ?? []).some((c) => c.made_by === "person");

/** Seconds to wait before asking again, or null when the state changes no more by itself. */
export function pollAfterSeconds(state: string): number | null {
  switch (state) {
    case "processing": return 5;
    case "created": case "in_progress": case "action_required": return 30;
    case "error": case "review_required": return 300; // supplier outage, or a person is deciding
    default: return null; // approved, declined, expired, cancelled
  }
}

export function checkEnvelope(rawBody: string, expectedTenant: string): Envelope {
  const env = JSON.parse(rawBody) as Envelope;
  if (env.tenant_reference !== expectedTenant) throw new WebhookRejected("tenant mismatch");
  return env;
}

export function signatureParts(headers: Record<string, string | undefined>, nowSeconds: number, toleranceSeconds: number):
  { timestamp: number; given: string[] } {
  const h = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
  const timestamp = Number(h["x-vitalos-timestamp"]);
  const given = (h["x-vitalos-signature"] ?? "").split(",").map((s) => s.trim()).filter(Boolean);
  if (!Number.isInteger(timestamp) || Math.abs(nowSeconds - timestamp) > toleranceSeconds) throw new WebhookRejected("stale or missing timestamp");
  return { timestamp, given };
}

export interface Store {
  /** True if this event ID was already applied (read-only check). */
  hasEvent(tenant: string, eventId: string): Promise<boolean>;
  /** Records the event ID after its effect is saved (same transaction as saveStatus where possible). */
  recordEvent(tenant: string, eventId: string): Promise<void>;
  latestRevision(tenant: string, verificationId: string): Promise<number>;
  saveStatus(tenant: string, status: IdentityStatus): Promise<void>;
}

export type CreateOptions = {
  policyId: string; policyVersion: number; country: string; documentType: DocumentType | (string & {});
  /** YYYY-MM-DD, of a person aged 18 or over. Never returned by the API. */
  expectedDateOfBirth?: string;
  /** 18 or more. Can raise the policy's minimum age, not lower it. */
  minimumAge?: number;
  /** Exactly an address registered with createReturnAddress. */
  returnUrl?: string;
};

export class VerifyClient {
  private readonly baseUrl: string;
  private readonly apiKey: string;
  private readonly fetchImpl: typeof fetch;

  constructor(baseUrl: string, apiKey: string, fetchImpl?: typeof fetch) {
    this.baseUrl = baseUrl;
    this.apiKey = apiKey;
    // Called as a plain function: Workers refuse a global fetch that is called as a method of another object.
    this.fetchImpl = fetchImpl ?? ((input, init) => fetch(input, init));
  }

  private async req<T>(path: string, init?: RequestInit): Promise<T> {
    const call = this.fetchImpl;
    const r = await call(`${this.baseUrl}${path}`, {
      ...init, headers: { Authorization: `Bearer ${this.apiKey}`, "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
    if (!r.ok) {
      const body = (await r.json().catch(() => ({}))) as { code?: unknown; request_id?: unknown };
      const wait = Number(r.headers.get("Retry-After") ?? NaN);
      throw new VerifyApiError(r.status, typeof body?.code === "string" ? body.code : "unknown",
        typeof body?.request_id === "string" ? body.request_id : null, Number.isFinite(wait) ? wait : null);
    }
    return (await r.json()) as T;
  }

  createVerification(reference: string, opts: CreateOptions, idempotencyKey: string): Promise<LinkResponse> {
    return this.req("/v1/verifications", { method: "POST", headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ external_reference: reference, policy_id: opts.policyId, policy_version: opts.policyVersion,
        country: opts.country, document_type: opts.documentType,
        ...(opts.expectedDateOfBirth === undefined ? {} : { expected_date_of_birth: opts.expectedDateOfBirth }),
        ...(opts.minimumAge === undefined ? {} : { minimum_age: opts.minimumAge }),
        ...(opts.returnUrl === undefined ? {} : { return_url: opts.returnUrl }) }) });
  }

  getVerification(id: string): Promise<Session> {
    return this.req(`/v1/verifications/${encodeURIComponent(id)}`);
  }

  /** A fresh one-use link for the same verification, never a second charge. The old link stops working. */
  createLink(id: string, idempotencyKey: string): Promise<LinkResponse> {
    return this.req(`/v1/verifications/${encodeURIComponent(id)}/links`, { method: "POST", headers: { "Idempotency-Key": idempotencyKey } });
  }

  /** Needs a key with return_addresses:manage. Use it once, when you set up; not from the app that creates verifications. */
  createReturnAddress(url: string, name: string): Promise<ReturnAddress> {
    return this.req("/v1/return-addresses", { method: "POST", body: JSON.stringify({ url, name }) });
  }

  listReturnAddresses(): Promise<{ items: ReturnAddress[] }> {
    return this.req("/v1/return-addresses");
  }

  deleteReturnAddress(id: string): Promise<{ id: string; state: string }> {
    return this.req(`/v1/return-addresses/${encodeURIComponent(id)}`, { method: "DELETE" });
  }
}

type VerifyFn = (rawBody: string, headers: Record<string, string | undefined>, secrets: string[], expectedTenant: string,
  nowSeconds?: number) => Envelope | Promise<Envelope>;

/** One processor per customer tenant: its own Verify tenant reference, API key and webhook secrets. */
export class EventProcessor {
  private readonly tenantReference: string;
  private readonly secrets: string[];
  private readonly client: VerifyClient;
  private readonly store: Store;
  private readonly verify: VerifyFn;

  constructor(tenantReference: string, secrets: string[], client: VerifyClient, store: Store, verify: VerifyFn) {
    this.tenantReference = tenantReference;
    this.secrets = secrets;
    this.client = client;
    this.store = store;
    this.verify = verify;
  }

  async handle(rawBody: string, headers: Record<string, string | undefined>, now?: number):
    Promise<{ outcome: "applied" | "duplicate" | "stale" | "ignored"; status?: IdentityStatus }> {
    const env = await this.verify(rawBody, headers, this.secrets, this.tenantReference, now);
    if (await this.store.hasEvent(this.tenantReference, env.id)) return { outcome: "duplicate" };
    if (!env.type.startsWith("verification.")) {
      await this.store.recordEvent(this.tenantReference, env.id);
      return { outcome: "ignored" };
    }
    const known = await this.store.latestRevision(this.tenantReference, env.resource_id);
    if (env.resource_version <= known) {
      await this.store.recordEvent(this.tenantReference, env.id);
      return { outcome: "stale" };
    }
    // Authoritative read before any consequential workflow change; events can arrive out of order.
    // If this throws, nothing is recorded, so the sender's retry is processed (verifier finding D-J).
    const latest = await this.client.getVerification(env.resource_id);
    if (latest.revision <= known) {
      await this.store.recordEvent(this.tenantReference, env.id);
      return { outcome: "stale" };
    }
    const status = toIdentityStatus(latest);
    await this.store.saveStatus(this.tenantReference, status);
    await this.store.recordEvent(this.tenantReference, env.id);
    return { outcome: "applied", status };
  }
}
