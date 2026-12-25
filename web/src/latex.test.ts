import { describe, expect, it } from "vitest";
import { hasPlaceholder, kindLabel, normalize, splitInline } from "./latex";

describe("normalize", () => {
  it("rewrites MathLive's special letters", () => {
    expect(normalize("\\int x\\exponentialE^{x}\\,\\differentialD x")).toBe("\\int xe^{x}\\,d x");
  });
  it("turns a cases block into a comma list", () => {
    expect(normalize("\\begin{cases}x+y&=3\\\\x-y&=1\\end{cases}")).toBe("x+y=3, x-y=1");
  });
  it("unwraps the \\mathrm MathLive puts inside \\operatorname", () => {
    expect(normalize("\\operatorname{\\mathrm{eigenvalues}}\\begin{pmatrix}2 & 1\\\\ 1 & 2\\end{pmatrix}")).toBe(
      "\\operatorname{eigenvalues}\\begin{pmatrix}2 & 1\\\\ 1 & 2\\end{pmatrix}",
    );
  });
  it("leaves ordinary input alone", () => {
    expect(normalize("  x^2-5x+6=0 ")).toBe("x^2-5x+6=0");
  });
});

describe("hasPlaceholder", () => {
  it("spots empty slots", () => {
    expect(hasPlaceholder("\\frac{1}{\\placeholder{}}")).toBe(true);
    expect(hasPlaceholder("\\frac{1}{x}")).toBe(false);
  });
});

describe("splitInline", () => {
  it("separates inline math from prose", () => {
    expect(splitInline("Use $u = x$ here.")).toEqual([
      { math: false, text: "Use " },
      { math: true, text: "u = x" },
      { math: false, text: " here." },
    ]);
  });
  it("keeps an unmatched dollar as text", () => {
    expect(splitInline("costs $5")).toEqual([
      { math: false, text: "costs " },
      { math: false, text: "$5" },
    ]);
  });
  it("handles math at both ends", () => {
    expect(splitInline("$a$ and $b$")).toEqual([
      { math: true, text: "a" },
      { math: false, text: " and " },
      { math: true, text: "b" },
    ]);
  });
});

describe("kindLabel", () => {
  it("names known kinds and falls back", () => {
    expect(kindLabel("indefinite_integral")).toBe("Indefinite integral");
    expect(kindLabel("double_integral")).toBe("Double integral");
    expect(kindLabel("new_kind")).toBe("new kind");
  });
});
