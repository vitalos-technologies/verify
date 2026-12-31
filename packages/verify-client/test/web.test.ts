// The Worker entry point, the new calls and polling. Everything here uses fakes; no network.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import { stripTypeScriptTypes } from "node:module";

import * as node from "../src/index.ts";
import { checkedByPerson, dateOfBirthMatches, minimumAgeReached, pollAfterSeconds, type Session, sign, VerifyApiError, VerifyClient, verifyWebhook, WebhookProcessor, WebhookRejected } from "../src/web.ts";

const fx = JSON.parse(readFileSync(new URL("./fixtures/signature.json", import.meta.url), "utf8"));
const source = (name: string) => readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8");

type Call = { url: string; method: string; headers: Record<string, string>; body: unknown };
function recorder(status = 200, body: unknown = {}, headers: Record<string, string> = {}): { calls: Call[]; fetch: typeof fetch } {
  const calls: Call[] = [];
  return { calls, fetch: (async (url: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(url), method: init?.method ?? "GET", headers: init?.headers as Record<string, string>,
      body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return new Response(JSON.stringify(body), { status, headers });
  }) as typeof fetch };
}

test("the Worker entry point runs with only fetch and Web Crypto", async () => {
  // A bare context: no process, Buffer, require or Node modules. Anything else would throw here.
  assert.doesNotMatch(source("web.ts") + source("core.ts"), /node:|\bBuffer\b|\bprocess\b|\brequire\(/);
  const context = vm.createContext({ crypto, TextEncoder, Uint8Array, fetch: () => { throw new Error("no network"); } });
  const js = [source("core.ts"), source("web.ts")].map((s) => stripTypeScriptTypes(s, { mode: "strip" }))
    .join("\n").replace(/^import .*$/gm, "").replace(/^export \* .*$/gm, "").replace(/^export /gm, "");
  const run = vm.runInContext(`(async () => { ${js}; return { sign, verifyWebhook }; })()`, context) as Promise<{ sign: typeof sign; verifyWebhook: typeof verifyWebhook }>;
  const web = await run;
  assert.equal(await web.sign(fx.secret, fx.timestamp, fx.body), fx.signature);
  const headers = { "x-vitalos-timestamp": String(fx.timestamp), "x-vitalos-signature": fx.signature };
  assert.equal((await web.verifyWebhook(fx.body, headers, [fx.secret], "ten_fixture", fx.timestamp)).resource_version, 3);
});

test("both entry points sign alike and refuse the same webhooks", async () => {
  assert.equal(await sign("whsec_é", 1, "{\"a\":\"ü\"}"), node.sign("whsec_é", 1, "{\"a\":\"ü\"}"));
  const h = (sig: string, ts = fx.timestamp) => ({ "X-Vitalos-Timestamp": String(ts), "X-Vitalos-Signature": sig });
  const cases: [string, Record<string, string>, string[], string, number, boolean][] = [
    [fx.body, h(fx.signature), [fx.secret], "ten_fixture", fx.timestamp, true],
    [fx.body, h(`v1=00, ${fx.signature}`), ["whsec_new", fx.secret], "ten_fixture", fx.timestamp + 300, true],
    [fx.body, h(fx.signature), ["whsec_wrong"], "ten_fixture", fx.timestamp, false],
    [fx.body, h(fx.signature), [], "ten_fixture", fx.timestamp, false],
    [fx.body, h(fx.signature), [fx.secret], "ten_fixture", fx.timestamp + 301, false],
    [fx.body + " ", h(fx.signature), [fx.secret], "ten_fixture", fx.timestamp, false],
    [fx.body, h(fx.signature), [fx.secret], "ten_other", fx.timestamp, false],
    [fx.body, h(""), [fx.secret], "ten_fixture", fx.timestamp, false],
    [fx.body, h(fx.signature.slice(0, -1)), [fx.secret], "ten_fixture", fx.timestamp, false],
    [fx.body, {}, [fx.secret], "ten_fixture", fx.timestamp, false],
  ];
  for (const [body, headers, secrets, tenant, now, ok] of cases) {
    if (ok) {
      assert.deepEqual(await verifyWebhook(body, headers, secrets, tenant, now), node.verifyWebhook(body, headers, secrets, tenant, now));
    } else {
      await assert.rejects(verifyWebhook(body, headers, secrets, tenant, now), WebhookRejected);
      assert.throws(() => node.verifyWebhook(body, headers, secrets, tenant, now), WebhookRejected);
    }
  }
});

test("the processor works with Web Crypto", async () => {
  const body = JSON.stringify({ id: "evt_1", type: "verification.completed", occurred_at: "2026-11-10T12:00:00Z",
    tenant_reference: "ten_A", resource_id: "ver_1", resource_version: 2, data: { state: "approved", reason_codes: [] } });
  const saved: string[] = [], events = new Set<string>();
  const { fetch } = recorder(200, { id: "ver_1", external_reference: "r", state: "approved", revision: 2, decision: null });
  const p = new WebhookProcessor("ten_A", ["s"], new VerifyClient("https://verify.example", "k", fetch), {
    hasEvent: async (_t, id) => events.has(id), recordEvent: async (_t, id) => { events.add(id); },
    latestRevision: async () => 0, saveStatus: async (_t, s) => { saved.push(s.identity); } });
  const headers = { "x-vitalos-timestamp": "1000", "x-vitalos-signature": await sign("s", 1000, body) };
  assert.equal((await p.handle(body, headers, 1000)).outcome, "applied");
  assert.equal((await p.handle(body, headers, 1000)).outcome, "duplicate");
  await assert.rejects(p.handle(body, { ...headers, "x-vitalos-signature": "v1=00" }, 1000), WebhookRejected);
  assert.deepEqual(saved, ["verified"]);
});

test("create sends only what was asked for", async () => {
  const { calls, fetch } = recorder(201, {});
  const c = new VerifyClient("https://verify.example", "key", fetch);
  const base = { policyId: "adult_identity", policyVersion: 1, country: "ZZ", documentType: "identity_card" };
  await c.createVerification("person-1", base, "idem-0001");
  const plain = { external_reference: "person-1", policy_id: "adult_identity", policy_version: 1, country: "ZZ", document_type: "identity_card" };
  assert.deepEqual(calls[0].body, plain); // unchanged for customers that do not use the new fields
  await c.createVerification("person-1", { ...base, expectedDateOfBirth: "1990-01-01", minimumAge: 18, returnUrl: "https://app.example/back" }, "idem-0002");
  assert.deepEqual(calls[1].body, { ...plain, expected_date_of_birth: "1990-01-01", minimum_age: 18, return_url: "https://app.example/back" });
  assert.equal(calls[1].headers["Idempotency-Key"], "idem-0002");
  assert.equal(calls[1].headers.Authorization, "Bearer key");
});

test("fresh link and return addresses", async () => {
  const { calls, fetch } = recorder();
  const c = new VerifyClient("https://verify.example", "key", fetch);
  await c.createLink("ver_1/../x", "idem-0003");
  await c.createReturnAddress("https://app.example/back", "My app");
  await c.listReturnAddresses();
  await c.deleteReturnAddress("ret_1");
  assert.deepEqual(calls.map((x) => `${x.method} ${x.url}`), [
    "POST https://verify.example/v1/verifications/ver_1%2F..%2Fx/links", "POST https://verify.example/v1/return-addresses",
    "GET https://verify.example/v1/return-addresses", "DELETE https://verify.example/v1/return-addresses/ret_1"]);
  assert.equal(calls[0].headers["Idempotency-Key"], "idem-0003");
  assert.deepEqual(calls[1].body, { url: "https://app.example/back", name: "My app" });
});

test("errors carry the code and the wait, never the request", async () => {
  const limited = new VerifyClient("https://verify.example", "key", recorder(429, { code: "rate_limited", message: "x", request_id: "req_1" }, { "Retry-After": "17" }).fetch);
  await assert.rejects(limited.getVerification("ver_1"), (e: VerifyApiError) =>
    e instanceof VerifyApiError && e.message === "Verify API 429" && e.code === "rate_limited" && e.requestId === "req_1" && e.retryAfterSeconds === 17);
  const broken = new VerifyClient("https://verify.example", "key", (async () => new Response("<html>", { status: 502 })) as typeof fetch);
  await assert.rejects(broken.getVerification("ver_1"), (e: VerifyApiError) => e.status === 502 && e.code === "unknown" && e.retryAfterSeconds === null);
});

test("the default fetch is called without a receiver, as Workers require", async () => {
  const original = globalThis.fetch;
  let receiver: unknown = "unset";
  globalThis.fetch = function (this: unknown) { receiver = this; return Promise.resolve(new Response("{}")); } as typeof fetch;
  try { await new VerifyClient("https://verify.example", "key").getVerification("v"); } finally { globalThis.fetch = original; }
  assert.equal(receiver, undefined);
});

test("yes, no and not known are read from the checks", () => {
  const s = (checks?: Session["checks"]): Session => ({ id: "v", external_reference: "r", state: "review_required", revision: 1, decision: null, checks });
  const c = (type: string, result: string, reason: string) => ({ id: "c", type, result, reasons: [reason] });
  assert.deepEqual(dateOfBirthMatches(s([c("date_of_birth_match", "fail", "date_of_birth.mismatch")])), { answer: "no", reasons: ["date_of_birth.mismatch"] });
  assert.equal(minimumAgeReached(s([c("minimum_age", "pass", "age.minimum_reached")])).answer, "yes");
  for (const r of ["inconclusive", "not_run", "error"]) assert.equal(minimumAgeReached(s([c("minimum_age", r, "age.not_known")])).answer, "not_known");
  assert.equal(minimumAgeReached(s([])).answer, "not_asked");
  assert.equal(dateOfBirthMatches(s()).answer, "not_asked");
  const byHand = s([{ ...c("minimum_age", "pass", "age.minimum_reached"), made_by: "person" }]);
  assert.equal(minimumAgeReached(byHand).answer, "yes"); // read in the same way
  assert.deepEqual([byHand, s([c("minimum_age", "pass", "x")]), s()].map(checkedByPerson), [true, false, false]);
});

test("polling stops at a final state and stays far below the limit", () => {
  for (const state of ["approved", "declined", "expired", "cancelled"]) assert.equal(pollAfterSeconds(state), null);
  for (const state of ["created", "in_progress", "processing", "action_required", "review_required", "error"]) assert.ok(pollAfterSeconds(state)! >= 5);
});
