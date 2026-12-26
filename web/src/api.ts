export type Step = {
  rule: string;
  why: string;
  latex: string | null;
  note: string | null;
  checked: string;
};

/** A textbook passage a method cites (phase 7). */
export type Citation = {
  book: string;
  section: string;
  title: string;
  url: string;
  license: string;
};

export type Method = {
  id: string;
  name: string;
  when: string;
  steps: Step[];
  step_count: number;
  answer: string;
  verified: boolean;
  /** "ai": proposed by a language model, then checked by SymPy like the rest. */
  origin?: "ai";
  source?: Citation;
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
  /** The job's id: where to ask again while more methods are on the way. */
  job?: string;
  /**
   * Methods proposed by the AI model: "pending" while they are being written and
   * checked, "done" once any that passed are in `methods`, "off" when AI suggestions
   * are paused (the month's budget is spent). Absent: none were asked for.
   */
  more?: "pending" | "done" | "off";
  error?: string;
};

export type SolveError = {
  message: string;
  /** For parse errors: where in the input it went wrong. */
  position?: number;
  length?: number;
  /** The problem is fine; trying again later may work (busy, rate limited, unreachable). */
  retryable?: boolean;
};

export type SolveResult = { ok: true; value: Solution } | { ok: false; error: SolveError };

/** How long to keep asking about a queued job, and how often. */
export const POLL_MS = 150;
export const GIVE_UP_MS = 45_000;
/** Waiting for AI-proposed methods: they take seconds, so ask less often. */
export const MORE_POLL_MS = 1000;
export const MORE_GIVE_UP_MS = 40_000;

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

export type JobStatus = "queued" | "running";

export type SolveOptions = {
  signal?: AbortSignal;
  /** Called while the job waits in the queue or runs, for the loading state. */
  onStatus?: (status: JobStatus) => void;
  fetcher?: Fetch;
  sleep?: (ms: number) => Promise<void>;
};

/** Worth a "Try again" button: the problem is fine, the moment wasn't. */
const RETRYABLE = new Set([429, 502, 503, 504]);

/**
 * POST the problem. The API answers 200 straight away when the solution is cached or
 * finishes within its short inline wait; otherwise 202 with a job to poll, which this
 * does until the job has an answer.
 */
export async function solve(latex: string, opts: SolveOptions = {}): Promise<SolveResult> {
  const { signal, onStatus } = opts;
  const fetcher = opts.fetcher ?? fetch;
  const sleep = opts.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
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
      onStatus?.(body.status === "running" ? "running" : "queued");
      if (Date.now() - started > GIVE_UP_MS) {
        return {
          ok: false,
          error: { message: "The solver is taking too long; try again in a moment.", retryable: true },
        };
      }
      await sleep(POLL_MS);
      resp = await fetcher(body.poll, { signal });
      body = await readJson(resp);
    }
    return toResult(resp, body);
  } catch (e) {
    if (signal?.aborted) throw e;
    return {
      ok: false,
      error: { message: "Can't reach the StepSolve API. Is `make up` running?", retryable: true },
    };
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
  const error: SolveError = {
    message: typeof body?.message === "string" ? body.message : `Request failed (${resp.status}).`,
  };
  if (typeof body?.position === "number") error.position = body.position;
  if (typeof body?.length === "number") error.length = body.length;
  if (RETRYABLE.has(resp.status)) error.retryable = true;
  return { ok: false, error };
}

export type WatchOptions = {
  signal?: AbortSignal;
  fetcher?: Fetch;
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
};

/**
 * While `value.more` is "pending", ask for the job again now and then until the AI
 * methods have been checked. Resolves with the final solution, or with `value` marked
 * "done" if it gives up (the methods found so far stand on their own).
 */
export async function watchMore(value: Solution, opts: WatchOptions = {}): Promise<Solution> {
  const fetcher = opts.fetcher ?? fetch;
  const sleep = opts.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  const now = opts.now ?? Date.now;
  if (value.more !== "pending" || !value.job) return value;
  const started = now();
  let latest = value;
  while (now() - started < MORE_GIVE_UP_MS) {
    await sleep(MORE_POLL_MS);
    if (opts.signal?.aborted) return latest;
    try {
      const resp = await fetcher(`/api/jobs/${value.job}`, { signal: opts.signal });
      if (resp.status === 200) {
        const body = (await resp.json()) as Solution;
        latest = { ...body, cache: value.cache, timings_ms: value.timings_ms };
        if (latest.more !== "pending") return latest;
      }
    } catch {
      if (opts.signal?.aborted) return latest;
    }
  }
  return { ...latest, more: "done" };
}
