import { describe, expect, it } from "vitest";
import { MORE_GIVE_UP_MS, MORE_POLL_MS, solve, watchMore, type Solution } from "./api";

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
    const r = await solve("x^2", { fetcher, sleep: noSleep });
    expect(r).toEqual({ ok: true, value: { ...solution, cache: "redis" } });
    expect(urls).toEqual(["/api/solve"]);
  });

  it("polls a queued job until it has an answer, reporting its status", async () => {
    const poll = "/api/jobs/" + "a".repeat(64);
    const { fetcher, urls } = scripted([
      [202, { job: "a".repeat(64), status: "queued", poll }],
      [202, { job: "a".repeat(64), status: "running", poll }],
      [200, solution],
    ]);
    const seen: string[] = [];
    const r = await solve("x^2", { fetcher, sleep: noSleep, onStatus: (s) => seen.push(s) });
    expect(r.ok).toBe(true);
    expect(urls).toEqual(["/api/solve", poll, poll]);
    expect(seen).toEqual(["queued", "running"]);
  });

  it("marks errors worth retrying", async () => {
    const busy = scripted([[503, { error: "busy", message: "The solver is busy; try again shortly." }]]);
    const r = await solve("x", { fetcher: busy.fetcher, sleep: noSleep });
    expect(r).toEqual({ ok: false, error: { message: "The solver is busy; try again shortly.", retryable: true } });
    const down = await solve("x", { fetcher: () => Promise.reject(new TypeError("offline")), sleep: noSleep });
    expect(!down.ok && down.error.retryable).toBe(true);
  });

  it("reports a failure that comes back while polling", async () => {
    const poll = "/api/jobs/" + "b".repeat(64);
    const { fetcher } = scripted([
      [202, { poll }],
      [422, { error: "timeout", message: "This problem took too long to solve." }],
    ]);
    const r = await solve("x^2", { fetcher, sleep: noSleep });
    expect(r).toEqual({ ok: false, error: { message: "This problem took too long to solve." } });
  });

  it("passes on rate limits and parse errors", async () => {
    const limited = scripted([[429, { error: "rate_limited", message: "Too many requests; wait a moment." }]]);
    expect(await solve("x", { fetcher: limited.fetcher, sleep: noSleep })).toEqual({
      ok: false,
      error: { message: "Too many requests; wait a moment.", retryable: true },
    });
    const parse = scripted([[400, { error: "parse", message: "Unexpected end", position: 4, length: 1 }]]);
    expect(await solve("\\int", { fetcher: parse.fetcher, sleep: noSleep })).toEqual({
      ok: false,
      error: { message: "Unexpected end", position: 4, length: 1 },
    });
  });
});

describe("watchMore", () => {
  const job = "b".repeat(64);
  const pending: Solution = { ...solution, job, more: "pending", cache: "solved", timings_ms: { total: 40 } };
  const ai = { id: "ai_1", name: "Tabular", when: "", steps: [], step_count: 0, answer: "", verified: true, origin: "ai" as const };

  it("asks again until the AI methods are in, keeping the first answer's timing", async () => {
    const { fetcher, urls } = scripted([
      [200, { ...pending, cache: "redis" }],
      [200, { ...solution, job, more: "done", methods: [ai], cache: "redis" }],
    ]);
    const final = await watchMore(pending, { fetcher, sleep: noSleep });
    expect(final.more).toBe("done");
    expect(final.methods).toEqual([ai]);
    expect(final.cache).toBe("solved");
    expect(final.timings_ms).toEqual({ total: 40 });
    expect(urls).toEqual([`/api/jobs/${job}`, `/api/jobs/${job}`]);
  });

  it("does nothing unless methods are pending", async () => {
    const { fetcher, urls } = scripted([]);
    const done = { ...pending, more: "done" as const };
    expect(await watchMore(done, { fetcher, sleep: noSleep })).toBe(done);
    expect(await watchMore({ ...solution }, { fetcher, sleep: noSleep })).toEqual({ ...solution });
    expect(urls).toEqual([]);
  });

  it("gives up after a while and keeps what it has", async () => {
    let t = 0;
    const replies: [number, unknown][] = Array.from({ length: 100 }, () => [200, pending]);
    const { fetcher } = scripted(replies);
    const sleep = async (ms: number) => {
      t += ms;
    };
    const final = await watchMore(pending, { fetcher, sleep, now: () => t });
    expect(final.more).toBe("done");
    expect(t).toBeGreaterThanOrEqual(MORE_GIVE_UP_MS - MORE_POLL_MS);
  });

  it("keeps going past errors", async () => {
    const { fetcher } = scripted([
      [503, { error: "unavailable" }],
      [200, { ...solution, job, more: "off" }],
    ]);
    expect((await watchMore(pending, { fetcher, sleep: noSleep })).more).toBe("off");
  });
});
