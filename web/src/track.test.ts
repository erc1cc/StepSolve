import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { MAX_BATCH, optedOut, Tracker, WAIT_MS, wayOf, type UsageEvent } from "./track";

const walk: UsageEvent = { name: "walk", kind: "limit", method: "lhopital", mode: "step", reached: 1, steps: 3 };

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

function sending() {
  const sent: { visit: string; events: UsageEvent[] }[] = [];
  return { sent, tracker: new Tracker((body) => void sent.push(JSON.parse(body)), "v") };
}

test("events wait a moment and go together", () => {
  const { sent, tracker } = sending();
  tracker.track(walk);
  tracker.track(walk);
  expect(sent).toHaveLength(0);
  vi.advanceTimersByTime(WAIT_MS);
  expect(sent).toEqual([{ visit: "v", events: [walk, walk] }]);
  vi.advanceTimersByTime(WAIT_MS * 3);
  expect(sent).toHaveLength(1);
});

test("a full batch, or a closing page, sends at once", () => {
  const { sent, tracker } = sending();
  for (let i = 0; i < MAX_BATCH; i++) tracker.track(walk);
  expect(sent).toHaveLength(1);
  tracker.track(walk);
  tracker.leave();
  tracker.track(walk); // reported by something that heard about the close later
  expect(sent.map((s) => s.events.length)).toEqual([MAX_BATCH, 1, 1]);
});

test("a send that throws is forgotten", () => {
  const tracker = new Tracker(() => {
    throw new Error("offline");
  }, "v");
  tracker.track(walk);
  expect(() => tracker.leave()).not.toThrow();
});

test("the browser's privacy settings are respected", () => {
  expect(optedOut({ globalPrivacyControl: true })).toBe(true);
  expect(optedOut({ doNotTrack: "1" })).toBe(true);
  expect(optedOut({ doNotTrack: null })).toBe(false);
});

test("how a problem was entered", () => {
  expect(wayOf("x", null)).toEqual({ input: "typed", edited: false });
  expect(wayOf("x", { way: "phone", text: "x" })).toEqual({ input: "phone", edited: false });
  expect(wayOf("x+1", { way: "phone", text: "x" })).toEqual({ input: "phone", edited: true });
  // Changed after it was solved: a new problem, not a misreading.
  expect(wayOf("x+1", { way: "phone", text: "x", asked: true })).toEqual({ input: "typed", edited: false });
  expect(wayOf("x+1", { way: "example", text: "x" })).toEqual({ input: "typed", edited: false });
});
