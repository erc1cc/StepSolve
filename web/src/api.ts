export type Step = {
  rule: string;
  why: string;
  latex: string | null;
  note: string | null;
  checked: string;
};

export type Method = {
  id: string;
  name: string;
  when: string;
  steps: Step[];
  step_count: number;
  answer: string;
  verified: boolean;
};

export type Solution = {
  kind: string;
  problem: string;
  answer: string | null;
  methods: Method[];
  rejected: { id: string; reason: string }[];
  timings_ms: Record<string, number>;
  worker_ms?: number;
  /** Where the answer came from: solved just now, or a cache tier. */
  cache?: "solved" | "redis" | "postgres" | "dynamodb";
  error?: string;
};

export type SolveError = {
  message: string;
  /** For parse errors: where in the input it went wrong. */
  position?: number;
  length?: number;
};

export type SolveResult = { ok: true; value: Solution } | { ok: false; error: SolveError };

/** How long to keep asking about a queued job, and how often. */
export const POLL_MS = 150;
export const GIVE_UP_MS = 45_000;

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

/**
 * POST the problem. The API answers 200 straight away when the solution is cached or
 * finishes within its short inline wait; otherwise 202 with a job to poll, which this
 * does until the job has an answer.
 */
export async function solve(
  latex: string,
  signal?: AbortSignal,
  fetcher: Fetch = fetch,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<SolveResult> {
  let resp: Response;
  try {
    resp = await fetcher("/api/solve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ latex }),
      signal,
    });
    let body = await readJson(resp);
    const started = Date.now();
    while (resp.status === 202 && typeof body?.poll === "string") {
      if (Date.now() - started > GIVE_UP_MS) {
        return { ok: false, error: { message: "The solver is taking too long; try again in a moment." } };
      }
      await sleep(POLL_MS);
      resp = await fetcher(body.poll, { signal });
      body = await readJson(resp);
    }
    return toResult(resp, body);
  } catch (e) {
    if (signal?.aborted) throw e;
    return { ok: false, error: { message: "Can't reach the StepSolve API. Is `make up` running?" } };
  }
}

async function readJson(resp: Response): Promise<Record<string, unknown> | null> {
  return (await resp.json().catch(() => null)) as Record<string, unknown> | null;
}

function toResult(resp: Response, body: Record<string, unknown> | null): SolveResult {
  if (resp.status === 200 && body) {
    const value = body as unknown as Solution;
    if (value.error) return { ok: false, error: { message: value.error } };
    return { ok: true, value };
  }
  if (resp.status === 422 && body?.detail) {
    return { ok: false, error: { message: "That input is too long or empty." } };
  }
  return {
    ok: false,
    error: {
      message: typeof body?.message === "string" ? body.message : `Request failed (${resp.status}).`,
      position: typeof body?.position === "number" ? body.position : undefined,
      length: typeof body?.length === "number" ? body.length : undefined,
    },
  };
}
