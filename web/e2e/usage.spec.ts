import { expect, test, type Page } from "@playwright/test";
import { fakeApi, solved } from "./fake-api";

type Sent = { visit: string; events: Record<string, unknown>[] };

/** What the page reports, in order. Call it after fakeApi: the last route added wins. */
async function reported(page: Page): Promise<Sent[]> {
  const got: Sent[] = [];
  await page.route("**/api/events", (route) => {
    got.push(route.request().postDataJSON() as Sent);
    return route.fulfill({ status: 204 });
  });
  return got;
}

const all = (got: Sent[]) => got.flatMap((s) => s.events);
const asks = (got: Sent[]) => all(got).filter((e) => e.name === "ask");
const LINK = "/?q=x%2By%3D3%2C%20x-y%3D1";

test("a solve and the methods opened are reported, without the problem", async ({ page }) => {
  await fakeApi(page, solved);
  const got = await reported(page);
  await page.goto(LINK);
  await expect(page.locator(".method")).toHaveCount(4);
  await page.getByRole("button", { name: /Next step/ }).click();
  await page.getByRole("button", { name: /Next step/ }).click();
  await page.keyboard.press("ArrowLeft"); // the furthest step counts, not the last looked at
  await page.locator(".method").nth(1).click();
  await expect.poll(() => all(got).length).toBe(2);
  expect(all(got)[0]).toMatchObject({ name: "ask", input: "link", edited: false, outcome: "ok" });
  expect(all(got)[1]).toMatchObject({ name: "walk", mode: "step", reached: 3 });
  // Leaving the page reports the method still open. Playwright can't see requests a page
  // makes while it really unloads, so only the event is played.
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pagehide")));
  await expect.poll(() => all(got).length).toBe(3);
  expect(all(got)[2]).toMatchObject({ name: "walk", reached: 1 });
  expect(new Set(got.map((s) => s.visit)).size).toBe(1);
  expect(JSON.stringify(got)).not.toContain("x+y");
  expect(await page.context().cookies()).toEqual([]);
});

test("correcting what was read is reported as edited", async ({ page }) => {
  await fakeApi(page, solved);
  const got = await reported(page);
  const problems = JSON.stringify({ problems: [{ latex: "x+1=2", ok: true }] });
  await page.route("**/api/read/image", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: problems }),
  );
  const picture = { name: "p.png", mimeType: "image/png", buffer: Buffer.from("x") };
  await page.goto("/");
  await page.getByLabel("Choose a picture").setInputFiles(picture);
  await expect(page.getByText("Is this right?")).toBeVisible();
  await page.getByRole("button", { name: /^Solve/ }).click();
  await expect.poll(() => asks(got).length).toBe(1);
  expect(asks(got)[0]).toMatchObject({ input: "picture", edited: false });

  await page.getByLabel("Choose a picture").setInputFiles(picture);
  await expect(page.locator(".method")).toHaveCount(0); // the new picture cleared the old answer
  const box = page.locator("math-field");
  await box.evaluate((mf) => {
    (mf as HTMLElement & { value: string }).value = "x+1=23";
    mf.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await box.press("Enter");
  await expect.poll(() => asks(got).length).toBe(2);
  expect(asks(got)[1]).toMatchObject({ input: "picture", edited: true });
});

test("nothing is reported when the browser asks not to be tracked", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, "globalPrivacyControl", { value: true }));
  await fakeApi(page, solved);
  const got = await reported(page);
  await page.goto(LINK);
  await expect(page.locator(".method")).toHaveCount(4);
  await page.waitForTimeout(2500);
  expect(got).toEqual([]);
});
