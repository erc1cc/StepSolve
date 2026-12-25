import { describe, expect, it } from "vitest";
import type { Method, Step } from "./api";
import { checksOf, fewestSteps, plural } from "./methods";

const step = (checked: string): Step => ({ rule: "r", why: "w", latex: "x", note: null, checked });
const method = (id: string, checks: string[]): Method => ({
  id,
  name: id,
  when: "",
  steps: checks.map(step),
  step_count: checks.length,
  answer: "x",
  verified: true,
});

describe("method cards", () => {
  it("lists each check once, in order", () => {
    expect(checksOf(method("m", ["exact", "numeric", "exact", "setup"]))).toEqual([
      "checked exactly",
      "checked numerically",
    ]);
  });
  it("marks the shortest method only when lengths differ", () => {
    const a = method("a", ["exact", "exact", "exact"]);
    const b = method("b", ["exact"]);
    expect([...fewestSteps([a, b])]).toEqual([1]);
    expect([...fewestSteps([a, a])]).toEqual([]);
    expect([...fewestSteps([b])]).toEqual([]);
  });
  it("pluralizes", () => {
    expect([plural(1, "step"), plural(3, "step"), plural(2, "method")]).toEqual(["1 step", "3 steps", "2 methods"]);
  });
});
