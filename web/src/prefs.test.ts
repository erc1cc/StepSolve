import { describe, expect, it } from "vitest";
import {
  addRecent,
  clearRecent,
  loadRecent,
  loadTheme,
  nextTheme,
  problemFrom,
  RECENT_MAX,
  saveTheme,
  urlWith,
} from "./prefs";

function memory(): Storage {
  const m = new Map<string, string>();
  return {
    getItem: (k) => m.get(k) ?? null,
    setItem: (k, v) => void m.set(k, v),
    removeItem: (k) => void m.delete(k),
    clear: () => m.clear(),
    key: () => null,
    get length() {
      return m.size;
    },
  };
}

describe("the problem in the address bar", () => {
  it("round-trips LaTeX through the query string", () => {
    const latex = "\\int_0^1 x^2 + 1\\,dx";
    const path = urlWith("https://stepsolve.example/?theme=x#top", latex);
    expect(problemFrom(new URL(path, "https://stepsolve.example").search)).toBe(latex);
    expect(path.endsWith("#top")).toBe(true);
  });
  it("removes it, and ignores an empty one", () => {
    expect(urlWith("https://s.example/?q=x%2B1", null)).toBe("/");
    expect(problemFrom("?q=%20%20")).toBeNull();
    expect(problemFrom("")).toBeNull();
  });
});

describe("recent problems", () => {
  it("keeps the newest first, without duplicates, up to the limit", () => {
    const s = memory();
    addRecent(s, "a");
    addRecent(s, "b");
    expect(addRecent(s, "a")).toEqual(["a", "b"]);
    for (let i = 0; i < 20; i++) addRecent(s, `p${i}`);
    expect(loadRecent(s)).toHaveLength(RECENT_MAX);
    expect(loadRecent(s)[0]).toBe("p19");
    clearRecent(s);
    expect(loadRecent(s)).toEqual([]);
  });
  it("survives broken or missing storage", () => {
    const s = memory();
    s.setItem("stepsolve:recent", "{not json");
    expect(loadRecent(s)).toEqual([]);
    expect(loadRecent(undefined)).toEqual([]);
    const throwing = { ...memory(), setItem: () => { throw new Error("quota"); } };
    expect(addRecent(throwing, "x")).toEqual(["x"]);
  });
});

describe("theme", () => {
  it("cycles system, light, dark and remembers anything but system", () => {
    expect([nextTheme("system"), nextTheme("light"), nextTheme("dark")]).toEqual(["light", "dark", "system"]);
    const s = memory();
    saveTheme(s, "dark");
    expect(loadTheme(s)).toBe("dark");
    saveTheme(s, "system");
    expect(s.getItem("stepsolve:theme")).toBeNull();
    s.setItem("stepsolve:theme", "purple");
    expect(loadTheme(s)).toBe("system");
  });
});
