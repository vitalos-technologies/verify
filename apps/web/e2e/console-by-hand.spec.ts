// Check by hand, both sides: the applicant sends drawn test pictures, a reviewer answers each question.
import AxeBuilder from "@axe-core/playwright";
import { type Browser, expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const API = "http://localhost:8100";
const OUT = process.env.SCREENS_DIR;
const seed = () => JSON.parse(readFileSync(join(__dirname, ".state/seed.json"), "utf8"));
const headers = () => ({ Authorization: `Bearer ${seed().api_key}`, "Content-Type": "application/json" });

async function picture(browser: Browser, text: string, round = false): Promise<{ name: string; mimeType: string; buffer: Buffer }> {
  const page = await browser.newPage({ viewport: { width: 1000, height: 680 } });
  await page.setContent(`<body style="margin:0;height:100vh;display:grid;place-items:center;background:#dfe7ee;font:700 44px sans-serif;text-align:center">
    <div style="border:6px solid #475569;border-radius:${round ? "50%" : "24px"};padding:90px;background:#fff">${text}</div>`);
  const buffer = await page.screenshot({ type: "jpeg" });
  await page.close();
  return { name: "photo.jpg", mimeType: "image/jpeg", buffer };
}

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
    await good(phone, "front", front, `${width}`);
    // Not a photo: said so, and nothing is lost.
    await phone.getByTestId("file").setInputFiles({ name: "x.jpg", mimeType: "image/jpeg", buffer: Buffer.from("no picture") });
    await expect(phone.getByRole("alert", { name: "There is a problem" })).toContainText("Use a JPEG or PNG photo.");
    await phone.getByTestId("camera").setInputFiles(await picture(browser, "SPECIMEN<br>born 1 JAN 1990"));
    await good(phone, "look", /is it clear/i, `${width}`);
    await phone.getByRole("button", { name: "Use this photo" }).click();
    if (width === 390) {
      await expect(h1(phone)).toHaveText(/back of your document/i);
      await phone.reload(); // the first photo is kept
      await expect(h1(phone)).toHaveText(/back of your document/i);
      await phone.getByTestId("file").setInputFiles(await picture(browser, "SPECIMEN<br>back"));
      await phone.getByRole("button", { name: "Use this photo" }).click();
    }
    await good(phone, "selfie", /your face/i, `${width}`);
    await phone.getByTestId("camera").setInputFiles(await picture(browser, "drawn<br>face", true));
    await phone.getByRole("button", { name: "Use this photo" }).click();
    await good(phone, "send", /send your photos/i, `${width}`);
    await phone.getByRole("button", { name: /^Change: / }).first().click();
    await expect(h1(phone)).toHaveText(front);
    await phone.getByTestId("file").setInputFiles(await picture(browser, "SPECIMEN<br>born 1 JAN 1990"));
    await phone.getByRole("button", { name: "Use this photo" }).click();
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
    for (const q of [/look genuine/, /valid today/, /same face/, /date of birth match/, /18 or over/]) {
      await page.getByRole("group", { name: q }).getByLabel("Yes").check();
    }
    await page.getByLabel("Approve").check();
    await page.getByLabel("Reason", { exact: true }).fill("Looked at every photo");
    await save.click();
    await expect(page.getByRole("alert").filter({ hasText: "Open every photo" })).toBeVisible(); // not without looking
    await page.getByLabel("Reason for viewing").fill("Checking the photos of this case");
    for (const _ of width === 390 ? [1, 2, 3] : [1, 2]) {
      const before = await page.locator(".thumb img").count();
      await page.getByRole("button", { name: "View", exact: true }).first().click();
      await expect(page.locator(".thumb img")).toHaveCount(before + 1);
    }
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
    await expect(page.getByText("by a person")).toHaveCount(5);
    if (OUT && width === 390) await page.screenshot({ path: join(OUT, "32-console-by-hand-done.png"), fullPage: true });
    const done = await state(v.id);
    expect(done.state).toBe("approved");
    expect(done.checks.every((c: { made_by?: string }) => c.made_by === "person")).toBe(true);
  });
}
