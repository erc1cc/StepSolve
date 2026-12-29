import { expect, test, type Page } from "@playwright/test";
import { fakeApi, solved } from "./fake-api";

const GOOD = {
  ok: true,
  checks: { postgres: true, redis: true, workers: true, queue: true, "jobs table": true },
  queue: { waiting: 2, full_at: 50 },
  speed_days: 7,
  ai_days: 30,
  speed: {
    cached: { p50: { ms: 4, at_least: false }, p95: { ms: 9, at_least: false } },
    new: { p50: { ms: 310, at_least: false }, p95: { ms: 2000, at_least: true } },
  },
  cache_rate: 0.64,
  ai_pass_rate: null,
};

const answer = (page: Page, body: unknown, status = 200) =>
  page.route("**/api/status", (r) =>
    r.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) }),
  );

test("the status page, reached from the front page", async ({ page }) => {
  await fakeApi(page, solved);
  await answer(page, GOOD);
  const reports: string[] = [];
  await page.goto("/");
  await page.getByRole("link", { name: "solver online" }).click();
  page.on("request", (r) => r.url().includes("/api/events") && reports.push(r.url()));
  await expect(page).toHaveURL(/\/status$/);
  await expect(page).toHaveTitle("Status · StepSolve");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Everything is working.");
  const main = page.getByRole("main");
  await expect(main.getByText("Working", { exact: true })).toHaveCount(5);
  for (const text of ["310 ms", "slowest 1 in 20: over 2 s", "4 ms", "19 in 20 within 9 ms", "64%", "Not enough yet"]) {
    await expect(main).toContainText(text);
  }
  await page.getByRole("link", { name: "StepSolve" }).click();
  await expect(page.locator("math-field")).toBeVisible();
  expect(reports).toEqual([]);
});

test("the status page says what is down", async ({ page }) => {
  await answer(page, { ...GOOD, ok: false, checks: { ...GOOD.checks, workers: false } });
  await page.goto("/status");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Something isn't working.");
  await expect(page.locator(".facts > div", { hasText: /^Solver/ })).toContainText("Down");
});

test("the status page survives the API being away", async ({ page }) => {
  await answer(page, {}, 502);
  await page.goto("/status");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("StepSolve can't be reached.");
});
