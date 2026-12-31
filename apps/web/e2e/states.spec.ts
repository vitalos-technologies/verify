// The applicant's less common screens at 390 and 320 px, at normal and doubled text size, plus the way back.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const API = "http://localhost:8100";
const OUT = process.env.SCREENS_DIR;
const HOME = "https://app.customer-a.example/welcome";
const headers = () => ({ Authorization: `Bearer ${JSON.parse(readFileSync(join(__dirname, ".state/seed.json"), "utf8")).api_key}`, "Content-Type": "application/json" });
let counter = 0;
const idem = () => `states-${Date.now()}-${process.pid}-${++counter}`;

async function api(path: string, body: unknown) {
  return fetch(`${API}${path}`, { method: "POST", headers: { ...headers(), "Idempotency-Key": idem() }, body: JSON.stringify(body) });
}

test.beforeAll(async () => {
  const r = await api("/v1/return-addresses", { url: HOME, name: "Customer A" });
  expect([201, 409]).toContain(r.status); // 409: registered by the other viewport's run
});

async function adult(): Promise<{ id: string; path: string }> {
  const r = await api("/v1/verifications", { external_reference: idem(), policy_id: "adult_identity", policy_version: 1, country: "ZZ",
    document_type: "identity_card", expected_date_of_birth: "1990-01-01", return_url: HOME });
  expect(r.status).toBe(201);
  const b = await r.json();
  return { id: b.session.id, path: new URL(b.hosted_url).pathname };
}

const h1 = (page: Page) => page.getByRole("heading", { level: 1 });
const wayBack = (page: Page) => page.getByRole("link", { name: "Back to Customer A" });

async function toCapture(page: Page, path: string) {
  await page.goto(path);
  await page.getByRole("button", { name: "Start" }).click();
  await page.getByLabel("I've read this").check();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(h1(page)).toHaveText(/check it.s you/i); // this policy asks for no email
}

async function submit(page: Page, scenario: string) {
  await page.getByRole("button", { name: "Use camera" }).click();
  await page.getByLabel(scenario).check();
  await page.getByRole("button", { name: "Submit" }).click();
}

/** Focus on the heading, no accessibility findings, and nothing cut off, also with text at 200%. */
async function good(page: Page, name: string, title: RegExp, newStep = true) {
  await expect(h1(page)).toHaveText(title);
  if (newStep) await expect(h1(page)).toBeFocused();
  const res = await new AxeBuilder({ page: page as never }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  expect(res.violations.map((v) => `${name}: ${v.id}`)).toEqual([]);
  const width = page.viewportSize()!.width;
  for (const size of ["100%", "200%"]) {
    await page.evaluate((s) => { document.documentElement.style.fontSize = s; }, size);
    const wide = await page.evaluate(() => [...document.querySelectorAll("body *")].filter((e) => {
      const r = e.getBoundingClientRect();
      return r.width > 1 && !e.closest(".sr-only, svg") && (r.right > document.documentElement.clientWidth + 1 || r.left < -1);
    }).map((e) => `${e.tagName}.${e.className}`));
    expect(wide, `${name} at ${size}, ${width}px`).toEqual([]);
    if (OUT && (size === "100%" || name === "completed")) await page.screenshot({ path: join(OUT, `20-${name}-${width}${size === "200%" ? "-text200" : ""}.png`), fullPage: true });
  }
  await page.evaluate(() => { document.documentElement.style.fontSize = ""; });
}

test("every step of the usual journey fits, also with text at 200%", async ({ page }) => {
  const s = await adult();
  await page.goto(s.path);
  await good(page, "intro", /confirm your identity/i);
  await expect(page.getByText("Your identity card")).toBeVisible();
  await page.getByRole("button", { name: "Start" }).click();
  await good(page, "notice", /your data/i);
  await page.getByLabel("I've read this").check();
  await page.getByRole("button", { name: "Continue" }).click();
  await good(page, "capture", /check it.s you/i);
  await submit(page, "All pass");
  await good(page, "completed", /^done$/i);
  // The way back is exactly the registered address, with nothing added.
  await expect(wayBack(page)).toHaveAttribute("href", HOME);
  let went = "";
  await page.route("https://app.customer-a.example/**", async (route) => {
    went = `${route.request().url()} referer=${route.request().headers()["referer"] ?? "none"}`;
    await route.fulfill({ contentType: "text/html", body: "<h1>Customer A</h1>" });
  });
  await wayBack(page).click();
  await expect(h1(page)).toHaveText("Customer A");
  expect(went).toBe(`${HOME} referer=none`);
});

for (const [scenario, state] of [["Another date of birth", "review_required"], ["Under 18", "review_required"]]) {
  test(`${scenario}: the applicant is told nothing about it`, async ({ page }) => {
    const s = await adult();
    await toCapture(page, s.path);
    await submit(page, scenario);
    await expect.poll(async () => (await (await fetch(`${API}/v1/verifications/${s.id}`, { headers: headers() })).json()).state).toBe(state);
    await expect(h1(page)).toHaveText(/^checking$/i);
    await expect(page.locator("main")).not.toContainText(/birth|\bage\b|18|review|1990/i);
    await expect(wayBack(page)).toBeVisible();
  });
}

test("supplier trouble after submitting: delayed, with nothing to do", async ({ page }) => {
  const s = await adult();
  await toCapture(page, s.path);
  await submit(page, "Provider error");
  await good(page, "delayed", /taking longer than usual/i);
  await expect(wayBack(page)).toBeVisible();
});

test("supplier outage before capture: progress kept, then it works", async ({ page }) => {
  const s = await adult();
  await toCapture(page, s.path);
  await page.route("**/applicant/attempts", (r) => r.fulfill({ status: 503, contentType: "application/json",
    body: JSON.stringify({ code: "provider.unavailable", message: "x", request_id: "req_x" }) }));
  await submit(page, "All pass");
  await good(page, "outage", /service unavailable/i);
  await page.unroute("**/applicant/attempts");
  await page.getByRole("button", { name: "Try again" }).click();
  await page.getByRole("button", { name: "Submit" }).click();
  await expect(h1(page)).toHaveText(/^done$/i);
});

test("retry limit, then expired: a clear end and the way back", async ({ page }) => {
  const s = await adult();
  await page.goto(s.path);
  await expect(h1(page)).toHaveText(/confirm your identity/i);
  const view = await page.evaluate(async () => (await fetch("/applicant/session")).json());
  for (const [status, title] of [["retry_limit", /no tries left/i], ["expired", /link expired/i]] as [string, RegExp][]) {
    await page.route("**/applicant/session", (r) => r.fulfill({ json: { ...view, status } }));
    await page.reload();
    await good(page, status, title);
    await expect(wayBack(page)).toBeVisible();
    await page.unroute("**/applicant/session");
  }
});

test("offline: told so, progress kept, and it goes on when the connection is back", async ({ page, context }) => {
  const s = await adult();
  await toCapture(page, s.path);
  await context.setOffline(true);
  await expect(page.getByText("Offline. Progress saved.")).toBeVisible();
  await submit(page, "All pass");
  await expect(page.getByRole("alert", { name: "There is a problem" })).toContainText("Connection lost");
  await good(page, "offline", /check it.s you/i, false); // same step, so focus stays on the button
  await context.setOffline(false);
  await expect(page.getByText("Offline. Progress saved.")).toBeHidden();
  await page.getByRole("button", { name: "Submit" }).click();
  await expect(h1(page)).toHaveText(/^done$/i);
});

test("opening the link without a connection can be repeated; the link is not used up", async ({ page }) => {
  const s = await adult();
  await page.route("**/applicant/exchange", (r) => r.abort());
  await page.goto(s.path);
  await good(page, "unreachable", /can.t connect/i);
  await page.unroute("**/applicant/exchange");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(h1(page)).toHaveText(/confirm your identity/i);
});

test("a fresh link continues the same verification after poor photos", async ({ page, browser }) => {
  const s = await adult();
  await toCapture(page, s.path);
  await submit(page, "Blurry photo");
  await good(page, "action-required", /please try again/i);
  const link = await (await api(`/v1/verifications/${s.id}/links`, undefined)).json();
  const phone = await (await browser.newContext()).newPage();
  await phone.goto(new URL(link.hosted_url).pathname);
  await expect(h1(phone)).toHaveText(/please try again/i);
  await phone.getByRole("button", { name: "Try again" }).click();
  await submit(phone, "All pass");
  await expect(h1(phone)).toHaveText(/^done$/i);
  await phone.context().close();
});

test("a 1280 px window at 200% zoom", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 400 });
  const s = await adult();
  await page.goto(s.path);
  await good(page, "intro-zoom", /confirm your identity/i);
});
