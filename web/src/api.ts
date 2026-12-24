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
  error?: string;
};

export type SolveError = {
  message: string;
  /** For parse errors: where in the input it went wrong. */
  position?: number;
  length?: number;
};

export type SolveResult = { ok: true; value: Solution } | { ok: false; error: SolveError };

export async function solve(latex: string, signal?: AbortSignal): Promise<SolveResult> {
  let resp: Response;
  try {
    resp = await fetch("/api/solve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ latex }),
      signal,
    });
  } catch (e) {
    if (signal?.aborted) throw e;
    return { ok: false, error: { message: "Can't reach the StepSolve API. Is `make up` running?" } };
  }
  const body = (await resp.json().catch(() => null)) as Record<string, unknown> | null;
  if (resp.ok && body) {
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
