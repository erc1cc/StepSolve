import { describe, expect, it } from "vitest";
import { solve } from "./api";

const solution = { kind: "derivative", problem: "x^2", answer: "2x", methods: [], rejected: [], timings_ms: {} };

/** A fetch that answers with each of `replies` in turn, and records the URLs asked. */
function scripted(replies: [number, unknown][]) {
  const urls: string[] = [];
  const fetcher = async (url: string) => {
    urls.push(url);
    const [status, body] = replies.shift() ?? [500, {}];
    return new Response(JSON.stringify(body), { status });
  };
  return { fetcher, urls };
}

const noSleep = async () => {};

describe("solve", () => {
  it("returns an answer that arrives at once", async () => {
    const { fetcher, urls } = scripted([[200, { ...solution, cache: "redis" }]]);
    const r = await solve("x^2", undefined, fetcher, noSleep);
    expect(r).toEqual({ ok: true, value: { ...solution, cache: "redis" } });
    expect(urls).toEqual(["/api/solve"]);
  });

  it("polls a queued job until it has an answer", async () => {
    const poll = "/api/jobs/" + "a".repeat(64);
    const { fetcher, urls } = scripted([
      [202, { job: "a".repeat(64), status: "queued", poll }],
      [202, { job: "a".repeat(64), status: "running", poll }],
      [200, solution],
    ]);
    const r = await solve("x^2", undefined, fetcher, noSleep);
    expect(r.ok).toBe(true);
    expect(urls).toEqual(["/api/solve", poll, poll]);
  });

  it("reports a failure that comes back while polling", async () => {
    const poll = "/api/jobs/" + "b".repeat(64);
    const { fetcher } = scripted([
      [202, { poll }],
      [422, { error: "timeout", message: "This problem took too long to solve." }],
    ]);
    const r = await solve("x^2", undefined, fetcher, noSleep);
    expect(r).toEqual({ ok: false, error: { message: "This problem took too long to solve." } });
  });

  it("passes on rate limits and parse errors", async () => {
    const limited = scripted([[429, { error: "rate_limited", message: "Too many requests; wait a moment." }]]);
    expect(await solve("x", undefined, limited.fetcher, noSleep)).toEqual({
      ok: false,
      error: { message: "Too many requests; wait a moment." },
    });
    const parse = scripted([[400, { error: "parse", message: "Unexpected end", position: 4, length: 1 }]]);
    expect(await solve("\\int", undefined, parse.fetcher, noSleep)).toEqual({
      ok: false,
      error: { message: "Unexpected end", position: 4, length: 1 },
    });
  });
});
