import { describe, expect, it } from "vitest";
import { summarize } from "./readiness";

describe("summarize", () => {
  it("lists failures first with their reason", () => {
    expect(
      summarize({
        status: "not_ready",
        checks: {
          postgres: { ok: true, detail: "ok" },
          workers: { ok: false, detail: "no live workers" },
        },
      }),
    ).toEqual(["✗ workers (no live workers)", "✓ postgres"]);
  });
});
