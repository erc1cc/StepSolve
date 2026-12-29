import { devices, expect, test, type Page } from "@playwright/test";
import { fakeApi, solved } from "./fake-api";

// A 40 x 20 white PNG.
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAACgAAAAUCAIAAABwJOjsAAAAHklEQVR4nO3NMQEAAAjDMMC/52ECvlRA00nqs3m9AwAAAAAAAAAAgMMWx2EDJWkqBKcAAAAASUVORK5CYII=",
  "base64",
);
const CODE = "abcdefghijklmnopqrstuv";
const picture = { name: "problem.png", mimeType: "image/png", buffer: PNG };

const value = (page: Page) =>
  page.locator("math-field").evaluate((mf) => (mf as HTMLElement & { value: string }).value.replace(/\s/g, ""));

async function reads(page: Page, status: number, body: unknown) {
  const got: { type: string; bytes: number }[] = [];
  await page.route("**/api/read/image", (route) => {
    const req = route.request();
    got.push({ type: req.headers()["content-type"] ?? "", bytes: req.postDataBuffer()?.length ?? 0 });
    return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
  });
  return got;
}

test("a picture lands in the box and waits for the student", async ({ page }) => {
  const sent = await fakeApi(page, solved);
  const got = await reads(page, 200, { problems: [{ latex: "x+y=3, x-y=1", ok: true }] });
  await page.goto("/");
  await page.getByLabel("Choose a picture").setInputFiles(picture);
  await expect(page.getByText("Is this right?")).toBeVisible();
  await expect(page.getByAltText("Your picture")).toBeVisible();
  expect(await value(page)).toBe("x+y=3,x-y=1");
  expect(got).toHaveLength(1);
  expect(got[0]?.bytes).toBeGreaterThan(50);
  expect(sent).toEqual([]); // nothing is solved until Solve is pressed
  await page.getByRole("button", { name: /^Solve/ }).click();
  await expect(page.locator(".method")).toHaveCount(4);
});

test("several problems in one picture can be switched between", async ({ page }) => {
  await fakeApi(page, solved);
  await reads(page, 200, {
    problems: [
      { latex: "x+1=2", ok: true },
      { latex: "\\int x^2", ok: false, message: "missing dx" },
    ],
  });
  await page.goto("/");
  await page.getByLabel("Choose a picture").setInputFiles(picture);
  const found = page.getByRole("group", { name: "Problems found" }).getByRole("button");
  await expect(found).toHaveCount(2);
  await found.nth(1).click();
  await expect(found.nth(1)).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/missing dx/)).toBeVisible();
  expect(await value(page)).toContain("\\int");
});

test("pasting a screenshot and dropping a file both work", async ({ page }) => {
  await fakeApi(page, solved);
  const got = await reads(page, 200, { problems: [{ latex: "x+1=2", ok: true }] });
  await page.goto("/");
  await expect(page.locator("math-field")).toBeVisible();
  const transfer = await page.evaluateHandle((b64) => {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], "shot.png", { type: "image/png" }));
    return dt;
  }, PNG.toString("base64"));
  await page.locator("math-field").evaluate((el, dt) => {
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true, composed: true }));
  }, transfer);
  await expect(page.getByText("Is this right?")).toBeVisible();
  await page.getByRole("button", { name: "Dismiss" }).click();
  await page.dispatchEvent("body", "dragover", { dataTransfer: transfer });
  await expect(page.getByText("Drop the picture to read it")).toBeVisible();
  await page.dispatchEvent("body", "drop", { dataTransfer: transfer });
  await expect(page.getByText("Is this right?")).toBeVisible();
  expect(got).toHaveLength(2);
});

test("a picture that can't be read says why and leaves the box alone", async ({ page }) => {
  await fakeApi(page, solved);
  await reads(page, 422, { error: "nothing_found", message: "No math problem found there." });
  await page.goto("/");
  await page.getByLabel("Choose a picture").setInputFiles(picture);
  await expect(page.getByText("No math problem found there.")).toBeVisible();
  expect(await value(page)).toBe("");
});

test("the desktop shows a code and receives what the phone sent", async ({ page }) => {
  await fakeApi(page, solved);
  let polls = 0;
  await page.route("**/api/handoff", (route) =>
    route.fulfill({ json: { id: "desktop-id", code: CODE, expires_in: 600 } }),
  );
  await page.route("**/api/handoff/desktop-id", (route) => {
    polls += 1;
    const states = [
      { status: "waiting", photo: 0 },
      { status: "opened", photo: 0 },
      { status: "done", photo: 1, problems: [{ latex: "2x+3=7", ok: true }] },
    ];
    return route.fulfill({ json: states[Math.min(polls, states.length) - 1] });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Your phone's camera" }).click();
  await expect(page.getByRole("img", { name: /QR code/ })).toBeVisible();
  await expect(page.getByText("Phone connected")).toBeVisible();
  await expect(page.getByText("Is this right?")).toBeVisible();
  expect(await value(page)).toBe("2x+3=7");
});

test.describe("on a phone", () => {
  const { defaultBrowserType: _, ...iphone } = devices["iPhone 15"];
  test.use(iphone);

  test("the scanned page takes a photo, retries, and notices an expired code", async ({ page }) => {
    const replies = [
      { status: 422, json: { message: "Too blurry." } },
      { status: 200, json: { status: "done", count: 1 } },
      { status: 404, json: { message: "Expired." } },
    ];
    await page.route(`**/api/handoff/${CODE}/open`, (route) => route.fulfill({ json: { status: "opened" } }));
    await page.route(`**/api/handoff/${CODE}/photo`, (route) => route.fulfill(replies.shift()!));
    await page.goto(`/#phone=${CODE}`);
    await expect(page.getByRole("heading", { name: "Photograph the problem" })).toBeVisible();
    await expect(page.locator("math-field")).toHaveCount(0);
    const camera = page.locator("input[type=file]");
    await expect(camera).toHaveAttribute("capture", "environment");
    await camera.setInputFiles(picture);
    await expect(page.getByText("Too blurry.")).toBeVisible();
    await camera.setInputFiles(picture);
    await expect(page.getByRole("heading", { name: "It's on your computer" })).toBeVisible();
    await camera.setInputFiles(picture);
    await expect(page.getByRole("heading", { name: "This link has expired" })).toBeVisible();
    await expect(camera).toHaveCount(0);
  });
});
