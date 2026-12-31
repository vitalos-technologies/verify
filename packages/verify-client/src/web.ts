// Vitalos Verify client for Cloudflare Workers and any other runtime with fetch and Web Crypto. No Node modules.
// Same names as the Node entry point; sign and verifyWebhook return promises here, because Web Crypto does.
import { checkEnvelope, type Envelope, EventProcessor, signatureParts, type Store, type VerifyClient, WebhookRejected } from "./core.ts";

export * from "./core.ts";

const utf8 = new TextEncoder();
const hmacKey = (secret: string, use: "sign" | "verify") =>
  crypto.subtle.importKey("raw", utf8.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [use]);

export async function sign(secret: string, timestamp: number, rawBody: string): Promise<string> {
  const mac = await crypto.subtle.sign("HMAC", await hmacKey(secret, "sign"), utf8.encode(`${timestamp}.${rawBody}`));
  return "v1=" + [...new Uint8Array(mac)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function verifyWebhook(rawBody: string, headers: Record<string, string | undefined>, secrets: string[],
  expectedTenant: string, nowSeconds = Math.floor(Date.now() / 1000), toleranceSeconds = 300): Promise<Envelope> {
  const { timestamp, given } = signatureParts(headers, nowSeconds, toleranceSeconds);
  const message = utf8.encode(`${timestamp}.${rawBody}`);
  for (const secret of secrets) {
    const key = await hmacKey(secret, "verify");
    for (const g of given) {
      const hex = /^v1=([0-9a-f]{64})$/.exec(g)?.[1];
      // subtle.verify compares in constant time.
      if (hex && await crypto.subtle.verify("HMAC", key, Uint8Array.from(hex.match(/../g)!, (h) => parseInt(h, 16)), message)) {
        return checkEnvelope(rawBody, expectedTenant);
      }
    }
  }
  throw new WebhookRejected("bad signature");
}

export class WebhookProcessor extends EventProcessor {
  constructor(tenantReference: string, secrets: string[], client: VerifyClient, store: Store) {
    super(tenantReference, secrets, client, store, verifyWebhook);
  }
}
