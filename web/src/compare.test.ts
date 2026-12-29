import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { Method, Solution } from "./api";
import { lengths, partner, sharedLines } from "./compare";

const { methods } = JSON.parse(
  readFileSync(new URL("../e2e/fixtures/system.json", import.meta.url), "utf8"),
) as Solution;
const [substitution, elimination, , cramer] = methods as [Method, Method, Method, Method];

describe("compare", () => {
  it("finds the lines two methods share, but not the answer", () => {
    // Both reach {x = 2, y = 1} as their third line; the fourth is the answer itself.
    expect([...sharedLines(substitution, elimination)]).toEqual([2]);
    expect([...sharedLines(elimination, substitution)]).toEqual([2]);
    expect(sharedLines(substitution, cramer).size).toBe(0);
  });

  it("says which is shorter", () => {
    expect(lengths(substitution, elimination)).toBe("Both take 4 steps.");
    expect(lengths(substitution, cramer)).toBe("Cramer's rule is 1 step shorter.");
    expect(lengths(cramer, substitution)).toBe("Cramer's rule is 1 step shorter.");
  });

  it("starts with the next method", () => expect([partner(0, 3), partner(2, 3)]).toEqual([1, 0]));
});
