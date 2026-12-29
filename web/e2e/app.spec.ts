import { expect, test, type Page } from "@playwright/test";
import { fakeApi, solved, SYSTEM } from "./fake-api";

const field = (page: Page) => page.locator("math-field");

/** Put LaTeX in the input as if typed, then submit with Enter. */
async function ask(page: Page, latex: string) {
  await field(page).evaluate((mf, value) => {
    (mf as HTMLElement & { value: string }).value = value;
    mf.dispatchEvent(new Event("input", { bubbles: true }));
  }, latex);
  await field(page).press("Enter");
}

const cards = (page: Page) => page.locator(".method");
const steps = (page: Page) => page.locator(".step");

test("solve a problem and walk through a method", async ({ page }) => {
  const sent = await fakeApi(page, solved);
  await page.goto("/");
  await expect(page.getByText("solver online")).toBeVisible();
  await ask(page, "x+y=3, x-y=1");

  await expect(cards(page)).toHaveCount(4);
  await expect(cards(page).nth(0)).toHaveAttribute("aria-current", "true");
  // Cramer's rule has the fewest steps.
  await expect(cards(page).filter({ hasText: "Fewest steps" })).toContainText("Cramer");
  expect(sent.map((l) => l.replace(/\s/g, ""))).toEqual(["x+y=3,x-y=1"]);
  await expect(page).toHaveURL(/\?q=x%2By%3D3/);

  // One step at a time: Next, then the arrow key.
  await expect(page.getByText("Step 1 of 4", { exact: true })).toBeVisible();
  await expect(steps(page)).toHaveCount(1);
  await page.getByRole("button", { name: /Next step/ }).click();
  await expect(steps(page)).toHaveCount(2);
  await page.keyboard.press("ArrowRight");
  await expect(page.getByText("Step 3 of 4", { exact: true })).toBeVisible();
  await page.keyboard.press("ArrowLeft");
  await expect(steps(page)).toHaveCount(2);
  // Screen readers hear the step's math as words, not LaTeX.
  await expect(page.locator(".walk [aria-live]")).not.toContainText("$");

  // Show all, and the "why?" note.
  await page.getByRole("button", { name: "Show all" }).click();
  await expect(steps(page)).toHaveCount(SYSTEM.methods[0]?.steps.length ?? 0);
  const why = steps(page).first().getByRole("button", { name: "Why?" });
  await why.click();
  await expect(why).toHaveAttribute("aria-expanded", "true");
  await expect(steps(page).first().locator(".why")).toBeVisible();

  // Another method; ↓ moves between cards.
  await cards(page).nth(0).focus();
  await page.keyboard.press("ArrowDown");
  await expect(cards(page).nth(1)).toHaveAttribute("aria-current", "true");
  await expect(page.locator(".walk")).toHaveAttribute("aria-label", /Elimination/);
});

test("try it first hides each result until it's revealed", async ({ page }) => {
  await fakeApi(page, solved);
  await page.goto("/");
  await ask(page, "x+y=3, x-y=1");
  await expect(page.locator(".answer .tex")).toBeVisible();
  await page.getByText("Try it first").click();
  await expect(page.locator(".state-hidden")).toHaveCount(1);
  // The answer at the top is hidden too, until asked for.
  await expect(page.locator(".answer .tex")).toHaveCount(0);
  await page.getByRole("button", { name: /Hidden while you try it/ }).click();
  await expect(page.locator(".answer .tex")).toBeVisible();
  await page.getByRole("button", { name: /Show the result/ }).click();
  await expect(page.locator(".state-hidden")).toHaveCount(0);
  await page.getByRole("button", { name: /Next step/ }).click();
  await expect(page.locator(".state-hidden")).toHaveCount(1);
  await page.locator(".state-hidden").click(); // or click the step itself
  await expect(page.locator(".state-hidden")).toHaveCount(0);
  // The setting is remembered.
  await page.reload();
  await expect(page.getByRole("checkbox", { name: "Try it first" })).toBeChecked();
});

test("a queued job is polled until it has an answer", async ({ page }) => {
  const job = "a".repeat(64);
  await fakeApi(
    page,
    () => ({ status: 202, body: { job, status: "queued", poll: `/api/jobs/${job}` } }),
    (n) => (n < 4 ? { status: 202, body: { job, status: "running", poll: `/api/jobs/${job}` } } : solved()),
  );
  await page.goto("/");
  await ask(page, "x+y=3, x-y=1");
  await expect(page.locator(".solving").getByRole("status")).toContainText(/Queued|Solving/);
  await expect(cards(page)).toHaveCount(4);
});

test("a parse error points at the problem", async ({ page }) => {
  await fakeApi(page, () => ({
    status: 400,
    body: { error: "parse", message: "Expected an integrand", position: 4, length: 1 },
  }));
  await page.goto("/");
  await ask(page, "\\int");
  await expect(page.getByRole("alert")).toContainText("Expected an integrand");
  await expect(page.locator(".where mark")).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Edit the problem" })).toBeVisible();
});

test("busy, then try again", async ({ page }) => {
  await fakeApi(page, (_, call) =>
    call === 1 ? { status: 503, body: { error: "busy", message: "The solver is busy; try again shortly." } } : solved(),
  );
  await page.goto("/");
  await ask(page, "x+y=3, x-y=1");
  await expect(page.getByRole("alert")).toContainText("busy");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(cards(page)).toHaveCount(4);
});

test("a shared link opens its problem, and back goes to the previous one", async ({ page }) => {
  const sent = await fakeApi(page, solved);
  await page.goto("/?q=" + encodeURIComponent("x^2-5x+6=0"));
  await expect(cards(page)).toHaveCount(4);
  expect(sent).toEqual(["x^2-5x+6=0"]);
  await page.locator(".examples .chip").first().click();
  await expect.poll(() => sent.length).toBe(2);
  await page.goBack();
  await expect.poll(() => sent.at(-1)).toBe("x^2-5x+6=0");
  await expect(page).toHaveURL(/q=x%5E2-5x%2B6%3D0/);
  await page.goBack();
  await expect(page.locator(".result")).toHaveCount(0); // back to the empty page
});

test("the palette inserts templates at the cursor", async ({ page }) => {
  await fakeApi(page, solved);
  await page.goto("/");
  await page.getByRole("button", { name: "Definite integral" }).click();
  await page.getByRole("button", { name: "Pi", exact: true }).click(); // fills the first slot
  const value = await field(page).evaluate((mf) => (mf as HTMLElement & { value: string }).value);
  expect(value).toMatch(/^\\int_\{?\\pi\}?\^/);
  await expect(page.getByText("Fill in the empty boxes first")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Solve/ })).toBeDisabled();
});

test("recent problems are kept, and can be cleared", async ({ page }) => {
  await fakeApi(page, solved);
  await page.goto("/");
  await ask(page, "x+y=3, x-y=1");
  await expect(cards(page)).toHaveCount(4);
  await page.goto("/");
  const recent = page.locator(".recent");
  await expect(recent.locator(".chip")).toHaveCount(1);
  await recent.getByRole("button", { name: "Clear" }).click();
  await expect(recent).toHaveCount(0);
});

test("the theme switch cycles auto, light and dark, and sticks", async ({ page }) => {
  await fakeApi(page, solved);
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  const html = page.locator("html");
  const button = page.getByRole("button", { name: /^Theme/ });
  await expect(html).not.toHaveAttribute("data-theme");
  await button.click();
  await expect(html).toHaveAttribute("data-theme", "light");
  await button.click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  // (polled: the background fades over 0.2 s)
  await expect.poll(() => page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe("rgb(19, 19, 18)");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark");
});

test("AI methods join the cards once checked, each citing its textbook passage", async ({ page }) => {
  const job = "c".repeat(64);
  const source = {
    book: "OpenStax Calculus Volume 2",
    section: "3.1 Integration by Parts",
    title: "Using Integration by Parts",
    url: "https://openstax.org/books/calculus-volume-2/pages/3-1-integration-by-parts",
    license: "CC BY-NC-SA 4.0",
  };
  const first = { ...SYSTEM, job, more: "pending" };
  const ai = {
    id: "ai_1",
    name: "Add the equations",
    when: "The $y$ terms have opposite signs.",
    steps: [{ rule: "Add", why: "The $y$ terms cancel.", latex: "2x=4", note: null, checked: "solution sets" }],
    step_count: 1,
    answer: "x = 2,\\quad y = 1",
    verified: true,
    origin: "ai",
    source,
  };
  await fakeApi(
    page,
    () => ({ status: 200, body: first }),
    (call) =>
      call < 2
        ? { status: 200, body: first }
        : { status: 200, body: { ...SYSTEM, job, more: "done", methods: [...SYSTEM.methods, ai] } },
  );
  await page.goto("/");
  await ask(page, "x+y=3, x-y=1");
  await expect(cards(page)).toHaveCount(4);
  await expect(page.getByText("Finding more methods…")).toBeVisible();
  await expect(cards(page)).toHaveCount(5, { timeout: 10_000 });
  await expect(page.getByText("Finding more methods…")).toHaveCount(0);
  const card = cards(page).nth(4);
  await expect(card.getByText("Suggested by AI")).toBeVisible();
  await expect(card.getByText("✓ Verified")).toBeVisible();
  await expect(cards(page).nth(0)).toHaveAttribute("aria-current", "true"); // the pick stays
  await card.click();
  const link = page.locator(".walk .source a");
  await expect(link).toHaveAttribute("href", source.url);
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(page.locator(".walk .source")).toContainText("Based on");
  await expect(page.locator(".walk .source")).toContainText("CC BY-NC-SA 4.0");
});

test("when AI suggestions are paused, the page says so", async ({ page }) => {
  await fakeApi(page, () => ({ status: 200, body: { ...SYSTEM, more: "off" } }));
  await page.goto("/");
  await ask(page, "x+y=3, x-y=1");
  await expect(page.getByText("AI suggestions are paused for the rest of the month.")).toBeVisible();
});

for (const system of ["dark", "light"] as const) {
  test(`the open math keyboard follows the theme button (${system} system)`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: system });
    await fakeApi(page, solved);
    await page.goto("/");
    await page.locator("math-field [part=virtual-keyboard-toggle]").click();
    const board = page.locator(".ML__keyboard .MLK__backdrop");
    await expect(board).toBeVisible();
    /** Light or dark, by how bright the keyboard's background is. */
    const shade = () =>
      board.evaluate((el) => {
        const [r = 0, g = 0, b = 0] = (getComputedStyle(el).backgroundColor.match(/[\d.]+/g) ?? []).map(Number);
        return r + g + b > 380 ? "light" : "dark";
      });
    const button = page.locator(".theme-btn");
    await expect.poll(shade).toBe(system); // Auto
    await button.click();
    await expect.poll(shade).toBe("light");
    await button.click();
    await expect.poll(shade).toBe("dark");
    await expect(board).toBeVisible(); // still open
    await button.click();
    await expect.poll(shade).toBe(system);
  });
}

test("compare two methods side by side", async ({ page }) => {
  await fakeApi(page, solved);
  await page.goto("/?q=x%2By%3D3%2C%20x-y%3D1");
  await page.getByRole("button", { name: "Compare two" }).click();
  const view = page.getByRole("region", { name: "Compare two methods" });
  const side = (name: string) => view.getByRole("article", { name });
  await expect(side("Substitution").getByRole("listitem")).toHaveCount(4);
  await expect(side("Elimination").getByRole("listitem")).toHaveCount(4);
  await expect(view.getByText("Both take 4 steps.")).toBeVisible();
  await expect(view.getByText("In both")).toHaveCount(2);

  await view.getByLabel("Second method").selectOption({ label: "Cramer's rule" });
  await expect(view.getByText("Cramer's rule is 1 step shorter.")).toBeVisible();
  await expect(view.getByText("In both")).toHaveCount(0);
  // Choosing the method on the other side swaps them, never the same one twice.
  await view.getByLabel("Second method").selectOption({ label: "Substitution" });
  await expect(view.getByLabel("First method").locator("option:checked")).toHaveText("Cramer's rule");

  await side("Cramer's rule").getByRole("button", { name: "Walk through this one" }).click();
  await expect(page.getByRole("region", { name: "Walkthrough: Cramer's rule" })).toBeVisible();
});

test("comparing doesn't spoil try it first", async ({ page }) => {
  await fakeApi(page, solved);
  await page.goto("/?q=x%2By%3D3%2C%20x-y%3D1");
  await page.getByText("Try it first").click();
  await page.getByRole("button", { name: "Compare two" }).click();
  const view = page.getByRole("region", { name: "Compare two methods" });
  await expect(view.getByText("Back-substitute", { exact: true })).toBeVisible();
  await expect(view.locator(".state")).toHaveCount(0);
  await view.getByRole("button", { name: "Show the results" }).click();
  await expect(view.locator(".state")).toHaveCount(8);
});
