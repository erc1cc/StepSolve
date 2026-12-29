import { describe, expect, it } from "vitest";
import { isStatusPage, NOT_ENOUGH, parts, showRate, showTime, showWaiting } from "./status";

describe("status", () => {
  it.each([
    [{ ms: 0.4, at_least: false }, "under 1 ms"],
    [{ ms: 4.2, at_least: false }, "4 ms"],
    [{ ms: 1234, at_least: false }, "1.2 s"],
    [{ ms: 2000, at_least: true }, "over 2 s"],
  ])("shows %o as %s", (time, text) => expect(showTime(time)).toBe(text));

  it("tells no rate from a rate of zero", () => {
    expect(showRate(null)).toBe(NOT_ENOUGH);
    expect(showRate(0)).toBe("0%");
    expect(showRate(0.754)).toBe("75%");
  });

  it("tells an empty queue from an unknown one", () => {
    expect(showWaiting({ waiting: 0, full_at: 50 })).toBe("None");
    expect(showWaiting({ waiting: null, full_at: 50 })).toBe("Unknown");
    expect(showWaiting({ waiting: 7, full_at: 50 })).toBe("7");
  });

  it("names the parts, new ones included", () => {
    expect(parts({ "something new": false, workers: true })).toEqual([
      { name: "Solver", ok: true },
      { name: "something new", ok: false },
    ]);
  });

  it("knows its own address", () => {
    expect(["/status", "/status/", "/", "/statuses"].map(isStatusPage)).toEqual([true, true, false, false]);
  });
});
