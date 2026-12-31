// Check by hand, both sides: the browser's test pattern stands in for every photo; a reviewer answers each question.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const API = "http://localhost:8100";
const OUT = process.env.SCREENS_DIR;
const seed = () => JSON.parse(readFileSync(join(__dirname, ".state/seed.json"), "utf8"));
const headers = () => ({ Authorization: `Bearer ${seed().api_key}`, "Content-Type": "application/json" });

const h1 = (page: Page) => page.getByRole("heading", { level: 1 });
async function good(page: Page, name: string, title: RegExp, width = "390") {
  await expect(h1(page)).toHaveText(title);
  await expect(h1(page)).toBeFocused();
  const res = await new AxeBuilder({ page: page as never }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  expect(res.violations.map((v) => `${name}: ${v.id}`)).toEqual([]);
  for (const size of ["200%", "100%"]) {
    await page.evaluate((s) => { document.documentElement.style.fontSize = s; }, size);
    const [scroll, client] = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    expect(scroll, `${name} at ${size}`).toBeLessThanOrEqual(client);
  }
  if (OUT) await page.screenshot({ path: join(OUT, `30-${name}-${width}.png`), fullPage: true });
}

async function verification(documentType: string) {
  const r = await fetch(`${API}/v1/verifications`, { method: "POST", headers: { ...headers(), "Idempotency-Key": `hand-${Date.now()}-${documentType}` },
    body: JSON.stringify({ external_reference: `hand-${Date.now()}`, policy_id: "adult_identity_by_hand", policy_version: 1, country: "ZZ",
      document_type: documentType, expected_date_of_birth: "1990-01-01" }) });
  expect(r.status).toBe(201);
  const b = await r.json();
  return { id: b.session.id as string, path: new URL(b.hosted_url).pathname };
}
const state = async (id: string) => (await (await fetch(`${API}/v1/verifications/${id}`, { headers: headers() })).json());

for (const width of [390, 320]) {
  test(`photos at ${width} px, then a reviewer's answers`, async ({ browser, page }) => {
    const v = await verification(width === 390 ? "identity_card" : "passport");
    const context = await browser.newContext({ viewport: { width, height: 740 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2, baseURL: "http://localhost:3100" });
    const phone = await context.newPage();
    await phone.goto(v.path);
    await phone.getByRole("button", { name: "Start" }).click();
    await expect(phone.getByText("A person checks your photos for")).toBeVisible();
    await phone.getByLabel("I've read this").check();
    await phone.getByRole("button", { name: "Continue" }).click();

    const front = width === 390 ? /front of your document/i : /photo page of your passport/i;
    const camera = () => phone.getByRole("button", { name: "Open camera" }).click();
    const shoot = async () => {
      await expect.poll(() => phone.locator("video").evaluate((v: HTMLVideoElement) => v.videoWidth)).toBeGreaterThan(0);
      await phone.getByRole("button", { name: "Take photo" }).click();
      await expect(h1(phone)).toHaveText(/is it clear/i);
    };
    const keep = () => phone.getByRole("button", { name: "Use this photo" }).click();
    await good(phone, "front", front, `${width}`);
    await expect(phone.locator("input[type=file]")).toHaveCount(0); // no way to choose an older photo
    // The camera refused: said so without blame, and it can be tried again.
    await phone.evaluate(() => { const d = navigator.mediaDevices, real = d.getUserMedia.bind(d);
      let first = true; d.getUserMedia = (c) => { if (first) { first = false; return Promise.reject(new DOMException("denied", "NotAllowedError")); } return real(c); }; });
    await camera();
    await expect(phone.getByRole("region", { name: /no camera available/i })).toContainText("Not an issue with your identity");
    await camera();
    await shoot();
    await good(phone, "look", /is it clear/i, `${width}`);
    await phone.getByRole("button", { name: "Take again" }).click();
    await shoot();
    let busy = 0; // the service is busy once: the same photo is sent again without asking the person
    await phone.route("**/photos/document_front", (r) => busy++ ? r.continue()
      : r.fulfill({ status: 503, json: { code: "photos_busy", message: "Busy at the moment." } }));
    await keep();
    await expect(h1(phone)).toHaveText(/the same side, tilted/i, { timeout: 15_000 });
    expect(busy).toBe(2);
    await phone.unroute("**/photos/document_front");
    await camera();
    await good(phone, "tilted", /^tilt the .* towards you\.$/i, `${width}`);
    await shoot();
    await keep();
    if (width === 390) {
      await expect(h1(phone)).toHaveText(/back of your document/i);
      await phone.reload(); // the first photos are kept
      await expect(h1(phone)).toHaveText(/back of your document/i);
      await camera();
      await shoot();
      await keep();
    }
    await expect(h1(phone)).toHaveText(/your face/i);
    await camera();
    await good(phone, "selfie", /^hold up /i, `${width}`);
    const asked = (await h1(phone).textContent())!;
    await shoot();
    await keep();
    await good(phone, "send", /send your photos/i, `${width}`);
    await phone.getByRole("button", { name: /^Take again: / }).first().click();
    await expect(h1(phone)).toHaveText(front);
    await camera();
    await shoot();
    await keep();
    await phone.getByRole("button", { name: "Send" }).click();
    await good(phone, "sent", /photos sent/i, `${width}`);
    expect((await state(v.id)).state).toBe("review_required");
    await context.close();

    await page.goto("/app/login");
    await page.getByLabel("Organisation ID").fill(seed().tenant_id);
    await page.getByLabel("User").fill(seed().owner_subject);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Verifications" })).toBeVisible();
    await page.goto(`/app/cases/${v.id}`);
    await page.getByRole("button", { name: "Claim" }).click();
    await expect(page.getByText("doesn't reliably spot a good forgery")).toBeVisible();
    const save = page.getByRole("button", { name: "Record answers" });
    await expect(page.getByLabel("Approve")).toBeDisabled();
    for (const q of [/look genuine/, /valid today/, /same face/, /show what was asked/, /date of birth match/, /18 or over/]) {
      await page.getByRole("group", { name: q }).getByLabel("Yes").check();
    }
    await page.getByLabel("Approve").check();
    await page.getByLabel("Reason", { exact: true }).fill("Looked at every photo");
    await save.click();
    await expect(page.getByRole("alert").filter({ hasText: "Open every photo" })).toBeVisible(); // not without looking
    await page.getByLabel("Reason for viewing").fill("Checking the photos of this case");
    for (const _ of width === 390 ? [1, 2, 3, 4] : [1, 2, 3]) {
      const before = await page.locator(".thumb img").count();
      await page.getByRole("button", { name: "View", exact: true }).first().click();
      await expect(page.locator(".thumb img")).toHaveCount(before + 1);
    }
    await expect(page.locator(".thumbs")).toContainText(asked); // the reviewer sees what was asked
    await expect(page.getByText("Right check digits don\u2019t prove a document is real")).toBeVisible();
    await page.getByLabel("Surname as printed").fill("Eriksson");
    await page.getByLabel("First names as printed").fill("Anna Maria");
    await page.getByLabel("Lines at the bottom or back").fill("P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10");
    await page.getByRole("button", { name: "Compare" }).click();
    await expect(page.locator(".row", { hasText: "Check digits" }).locator(".pill")).toHaveText("Agrees");
    await expect(page.locator(".row", { hasText: "Expiry date" }).locator(".pill")).toHaveText("Look again");
    await page.getByRole("button", { name: "View date" }).click();
    await expect(page.getByText("1 January 1990")).toBeVisible();
    const res = await new AxeBuilder({ page: page as never }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(res.violations.map((x) => x.id)).toEqual([]);
    if (OUT && width === 390) await page.screenshot({ path: join(OUT, "31-console-by-hand.png"), fullPage: true });
    await page.getByRole("group", { name: /same face/ }).getByLabel("tell").check();
    await expect(page.getByLabel("Approve")).toBeDisabled();
    await expect(save).toBeDisabled();
    await page.getByRole("group", { name: /same face/ }).getByLabel("Yes").check();
    if (!(await page.getByLabel("Reason", { exact: true }).inputValue())) await page.getByLabel("Reason", { exact: true }).fill("Looked at every photo");
    await save.click();
    await expect(page.locator(".titlerow .pill")).toHaveText("Verified");
    await expect(page.getByText("by a person")).toHaveCount(6);
    if (OUT && width === 390) await page.screenshot({ path: join(OUT, "32-console-by-hand-done.png"), fullPage: true });
    const done = await state(v.id);
    expect(done.state).toBe("approved");
    expect(done.checks.every((c: { made_by?: string }) => c.made_by === "person")).toBe(true);
  });
}
