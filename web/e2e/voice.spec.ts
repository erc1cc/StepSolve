import { expect, test, type Page } from "@playwright/test";
import { fakeApi, solved } from "./fake-api";

// Chromium plays a beeping test tone as the microphone and allows it without asking.
test.use({
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

type Got = { audio: number; text: string[] };

/** Stand in for the server: a word for every 300 ms of audio, then `end` once it hears "stop". */
async function listener(page: Page, end: unknown): Promise<Got> {
  const got: Got = { audio: 0, text: [] };
  await page.routeWebSocket("**/api/read/voice", (ws) => {
    ws.onMessage((m) => {
      if (typeof m === "string") {
        got.text.push(m);
        if (m === "stop") ws.send(JSON.stringify(end));
      } else {
        got.audio += m.length;
        ws.send(JSON.stringify({ type: "partial", heard: "x plus one equals two" }));
      }
    });
    ws.send(JSON.stringify({ type: "ready" }));
  });
  return got;
}

test("a spoken problem is shown as it's heard, then lands in the box", async ({ page }) => {
  const sent = await fakeApi(page, solved);
  const got = await listener(page, { type: "done", heard: "x plus one equals two", problems: [{ latex: "x+1=2", ok: true }] });
  await page.goto("/");
  await page.getByRole("button", { name: "Your voice" }).click();
  await expect(page.getByText("x plus one equals two")).toBeVisible();
  await page.waitForTimeout(1000);
  await page.getByRole("button", { name: "Done talking" }).click();
  await expect(page.getByText("Is this right?")).toBeVisible();
  const value = await page.locator("math-field").evaluate((mf) => (mf as HTMLElement & { value: string }).value);
  expect(value.replace(/\s/g, "")).toBe("x+1=2");
  expect(got.text).toEqual(["stop"]);
  // About a second of 16 kHz, 16-bit audio (32,000 bytes): the rate conversion is right.
  expect(got.audio).toBeGreaterThan(24_000);
  expect(got.audio).toBeLessThan(120_000);
  expect(got.audio % 2).toBe(0);
  expect(sent).toEqual([]);
});

test("cancelling and errors", async ({ page }) => {
  await fakeApi(page, solved);
  const got = await listener(page, { type: "error", message: "Didn't catch that." });
  await page.goto("/");
  await page.getByRole("button", { name: "Your voice" }).click();
  await expect(page.getByText("x plus one equals two")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByText("x plus one equals two")).toHaveCount(0);
  await expect.poll(() => got.text).toEqual(["cancel"]);
  await page.getByRole("button", { name: "Your voice" }).click();
  await expect(page.getByText("x plus one equals two")).toBeVisible();
  await page.getByRole("button", { name: "Done talking" }).click();
  await expect(page.getByText("Didn't catch that.")).toBeVisible();
});
