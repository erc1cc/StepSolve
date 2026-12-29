/** The public status page's data (GET /api/status), and how its figures read. */

export type Time = { ms: number; at_least: boolean };
export type Speed = { p50: Time; p95: Time };
export type Status = {
  ok: boolean;
  checks: Record<string, boolean>;
  queue: { waiting: number | null; full_at: number };
  speed_days: number;
  ai_days: number;
  speed: { cached: Speed | null; new: Speed | null };
  cache_rate: number | null;
  ai_pass_rate: number | null;
};

export const NOT_ENOUGH = "Not enough yet";

/** The site is several parts; each gets a plain name, listed in this order. */
const PARTS: Record<string, string> = {
  workers: "Solver",
  queue: "Queue for the solver",
  "jobs table": "Progress tracking",
  redis: "Quick memory",
  postgres: "Database",
};

export function parts(checks: Record<string, boolean>): { name: string; ok: boolean }[] {
  const order = Object.keys(PARTS);
  const place = (id: string) => (order.includes(id) ? order.indexOf(id) : order.length);
  return Object.entries(checks)
    .sort(([a], [b]) => place(a) - place(b))
    .map(([id, ok]) => ({ name: PARTS[id] ?? id, ok }));
}

/** 4.2 -> "4 ms", 1234 -> "1.2 s"; "over 2 s" when it's only known to be longer. */
export function showTime(t: Time): string {
  const text = t.ms >= 1000 ? `${Number((t.ms / 1000).toFixed(1))} s` : t.ms < 1 ? "under 1 ms" : `${Math.round(t.ms)} ms`;
  return t.at_least ? `over ${text}` : text;
}

export function showRate(rate: number | null): string {
  return rate === null ? NOT_ENOUGH : `${Math.round(rate * 100)}%`;
}

export function showWaiting(q: Status["queue"]): string {
  if (q.waiting === null) return "Unknown";
  return q.waiting === 0 ? "None" : String(q.waiting);
}

export async function fetchStatus(signal?: AbortSignal): Promise<Status> {
  const resp = await fetch("/api/status", { signal });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return (await resp.json()) as Status;
}

export function isStatusPage(pathname: string): boolean {
  return pathname.replace(/\/$/, "") === "/status";
}
