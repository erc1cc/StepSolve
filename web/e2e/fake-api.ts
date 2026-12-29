import { readFileSync } from "node:fs";
import type { Page, Route } from "@playwright/test";

/** A real solution from the solver (x + y = 3, x − y = 1: four methods). */
export const SYSTEM = JSON.parse(readFileSync(new URL("./fixtures/system.json", import.meta.url), "utf8")) as {
  methods: { name: string; steps: { rule: string }[] }[];
  [k: string]: unknown;
};

export type Reply = { status: number; body: unknown };
type Handler = (latex: string, call: number) => Reply;

/**
 * Stand in for the API. `solve` answers POST /api/solve; `poll`, if given, answers
 * GET /api/jobs/<id>. Returns the problems the page sent, in order.
 */
export async function fakeApi(page: Page, solve: Handler, poll?: (call: number) => Reply): Promise<string[]> {
  const sent: string[] = [];
  let polls = 0;
  const reply = (route: Route, r: Reply) =>
    route.fulfill({ status: r.status, contentType: "application/json", body: JSON.stringify(r.body) });

  await page.route("**/api/readyz", (route) =>
    reply(route, { status: 200, body: { status: "ready", checks: {} } }),
  );
  await page.route("**/api/events", (route) => route.fulfill({ status: 204 }));
  await page.route("**/api/solve", (route) => {
    const latex = (route.request().postDataJSON() as { latex: string }).latex;
    sent.push(latex);
    return reply(route, solve(latex, sent.length));
  });
  await page.route("**/api/jobs/*", (route) => {
    polls += 1;
    return reply(route, poll ? poll(polls) : { status: 404, body: { error: "not_found" } });
  });
  return sent;
}

export const solved = (): Reply => ({ status: 200, body: SYSTEM });
