// Vitalos Verify client, Node entry point (VV-013, 26_API_contract_guide §Workforce integration).
// In a Cloudflare Worker or another runtime without Node modules, import "@vitalos/verify-client/web" instead.
// - Server-side only: the API key and webhook secrets live in the customer's server secrets.
// - Webhooks are verified (HMAC-SHA256, 5-minute tolerance), bound to the expected tenant,
//   de-duplicated by event ID and ordered by resource_version.
// - Before a consequential transition the latest result is fetched from the API (authoritative).
// - The mapped status describes identity assurance only. It is never right-to-work or eligibility.
import { createHmac, timingSafeEqual } from "node:crypto";

import { checkEnvelope, type Envelope, EventProcessor, signatureParts, type Store, type VerifyClient, WebhookRejected } from "./core.ts";

export * from "./core.ts";

export function sign(secret: string, timestamp: number, rawBody: string): string {
  return "v1=" + createHmac("sha256", secret).update(`${timestamp}.${rawBody}`).digest("hex");
}

export function verifyWebhook(rawBody: string, headers: Record<string, string | undefined>, secrets: string[],
  expectedTenant: string, nowSeconds = Math.floor(Date.now() / 1000), toleranceSeconds = 300): Envelope {
  const { timestamp, given } = signatureParts(headers, nowSeconds, toleranceSeconds);
  const ok = secrets.some((secret) => {
    const expected = Buffer.from(sign(secret, timestamp, rawBody));
    return given.some((g) => { const b = Buffer.from(g); return b.length === expected.length && timingSafeEqual(b, expected); });
  });
  if (!ok) throw new WebhookRejected("bad signature");
  return checkEnvelope(rawBody, expectedTenant);
}

export class WebhookProcessor extends EventProcessor {
  constructor(tenantReference: string, secrets: string[], client: VerifyClient, store: Store) {
    super(tenantReference, secrets, client, store, verifyWebhook);
  }
}
