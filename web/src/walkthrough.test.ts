import { describe, expect, it } from "vitest";
import { current, isFinished, isHidden, isVisible, startWalk, walk, type Steps, type Walk } from "./walkthrough";

const three = (tryFirst = false): Steps => ({ total: 3, hasResult: () => true, tryFirst });

function run(w: Walk, s: Steps, ...types: ("next" | "back")[]): Walk {
  return types.reduce((acc, type) => walk(acc, { type }, s), w);
}

describe("step by step", () => {
  it("starts on the first step and moves with Next and Back", () => {
    const s = three();
    let w = startWalk();
    expect([isVisible(w, 0), isVisible(w, 1)]).toEqual([true, false]);
    w = run(w, s, "next", "next");
    expect(current(w)).toBe(2);
    expect(isFinished(w, s)).toBe(true);
    w = run(w, s, "next"); // past the end: stays
    expect(w.shown).toBe(3);
    w = run(w, s, "back", "back", "back", "back");
    expect(w.shown).toBe(1); // never below the first step
  });

  it("shows everything in 'all' mode, where Next and Back do nothing", () => {
    const s = three();
    const w = walk(startWalk(), { type: "mode", mode: "all" }, s);
    expect([0, 1, 2].every((i) => isVisible(w, i))).toBe(true);
    expect(run(w, s, "next", "back")).toBe(w);
    expect(isFinished(w, s)).toBe(true);
  });

  it("restarts from the first step in the same mode", () => {
    const s = three();
    const w = walk(run(startWalk(), s, "next", "next"), { type: "restart" }, s);
    expect(w.shown).toBe(1);
    expect(w.mode).toBe("step");
  });
});

describe("try it first", () => {
  it("hides each result until Next reveals it, then moves on", () => {
    const s = three(true);
    let w = startWalk();
    expect(isHidden(w, s, 0)).toBe(true);
    w = run(w, s, "next"); // reveals step 1's result
    expect([w.shown, isHidden(w, s, 0)]).toEqual([1, false]);
    w = run(w, s, "next"); // now shows step 2, still hidden
    expect([w.shown, isHidden(w, s, 1)]).toEqual([2, true]);
    w = run(w, s, "next", "next", "next");
    expect(isFinished(w, s)).toBe(true);
  });

  it("never hides a step that has no result to show", () => {
    const s: Steps = { total: 2, hasResult: (i) => i === 1, tryFirst: true };
    expect(isHidden(startWalk(), s, 0)).toBe(false);
    expect(isHidden(startWalk(), s, 1)).toBe(true);
  });

  it("reveal and why are per step", () => {
    const s = three(true);
    let w = walk(startWalk(), { type: "reveal", index: 2 }, s);
    expect(isHidden(w, s, 2)).toBe(false);
    w = walk(w, { type: "why", index: 1 }, s);
    expect(w.why.has(1)).toBe(true);
    w = walk(w, { type: "why", index: 1 }, s);
    expect(w.why.has(1)).toBe(false);
  });
});
