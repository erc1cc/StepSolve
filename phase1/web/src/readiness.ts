export type CheckState = { ok: boolean; detail: string };
export type Readiness = { status: "ready" | "not_ready"; checks: Record<string, CheckState> };

/** One line per dependency, failures first, for the phase 1 status panel. */
export function summarize(r: Readiness): string[] {
  return Object.entries(r.checks)
    .sort(([, a], [, b]) => Number(a.ok) - Number(b.ok))
    .map(([name, c]) => `${c.ok ? "✓" : "✗"} ${name}${c.ok ? "" : ` (${c.detail})`}`);
}

export async function fetchReadiness(signal?: AbortSignal): Promise<Readiness> {
  // readyz answers 503 with a full body when something is down, so don't treat !ok as fatal.
  const resp = await fetch("/api/readyz", { signal });
  return (await resp.json()) as Readiness;
}
