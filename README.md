# StepSolve

Type, photograph or say a calculus or linear algebra problem. StepSolve shows several techniques for solving it, each checked step by step by SymPy, and walks you through the one you pick.

The full design and phase plan are in [DESIGN.md](DESIGN.md).

**Status:** phase 5. Typed problems (including definite and double integrals) are solved with SymPy-only methods, each step verified, inside a sandboxed process pool, and shown in the browser. Jobs travel over SQS with their state in DynamoDB; answers are cached in Redis and kept in Postgres, so a repeated problem comes back in a few milliseconds. The AWS deploy (Terraform, GitHub Actions, one EC2 instance behind CloudFront) is in [DEPLOY.md](DEPLOY.md), including the phase 5 steps. Phase 6 is the full frontend.

## Run it locally

You need [uv](https://docs.astral.sh/uv/), Node 24 and Docker (OrbStack on a Mac).

```sh
make setup         # Python + web dependencies
make smoke         # start the stack, wait until ready, solve a problem through it
make check         # lint, type-check, tests, web build
make sandbox-test  # sandbox abuse tests inside the worker image (seccomp + cgroups on)
make queue-test    # queue fault tests on the local SQS/DynamoDB stand-ins and Postgres
make bench         # every golden problem through the stack, then again from the cache
make infra-check   # terraform fmt + validate (no AWS calls)
make web           # the UI at http://localhost:5173 (with the stack up)
make down
```

## Try it

In the browser: `make up`, then `make web`, and open http://localhost:5173. Type into the box the way you would in Desmos (`int`, `sqrt`, `lim`, `/`, `^`, `_`), press Enter, then pick a method on the left to walk through its steps. The chips under the box are ready-made examples.


Solve on your machine, no Docker (the solver runs in-process, without the sandbox):

```sh
uv run stepsolve-solve '\int x e^x\,dx'
uv run stepsolve-solve '\lim_{x\to 4}\frac{\sqrt{x}-2}{x-4}'
uv run stepsolve-solve '\sqrt{x+1} = x - 1'      # squaring adds x = 0; the check step drops it
uv run stepsolve-solve 'x+y+z=6, 2x-y+z=3, x+2y-z=2'
uv run stepsolve-solve '\operatorname{eigenvalues}\begin{pmatrix}2&1\\1&2\end{pmatrix}'
uv run stepsolve-solve --rejected '\int \sin^2 x\,dx'   # also show methods that didn't apply
uv run stepsolve-parse '\int_0^2 x^2\,dx'        # what the parser and canonicalizer see
```

Through the running stack (`make smoke` first), where it runs in the sandbox:

```sh
curl -s localhost:8000/api/solve -H 'content-type: application/json' \
  -d '{"latex": "\\frac{d}{dx} x^x"}' | python3 -m json.tool
curl -s localhost:8000/api/sandbox | python3 -m json.tool   # protections + counters per worker
curl -s localhost:8000/api/solve -H 'content-type: application/json' \
  -d '{"latex": "2^{2^{2^{99}}}"}'                           # stopped by the CPU limit: 422
make bench                                                   # p50/p95, misses and cache hits
```

## How solving works

1. **Parse and canonicalize** (phase 2): input → tree → normal form and cache hash.
2. **Propose**: each problem kind has method generators (`packages/core/src/stepsolve_core/solve/`). A method is a chain of states, from the problem to the answer.
3. **Prove**: `verify.py` checks every link with SymPy. Equal values; the same function for a rewritten limit; the same solution set for equations, with squaring marked as "may add solutions" and a check step that must remove exactly the extras; row-equivalence for matrix steps; claims such as du = 2x dx. The answer must also match SymPy's own. A method that fails anywhere is dropped. If none passes, SymPy's direct answer is shown instead.

The sandbox (`packages/sandbox`) is a preforked pool. Each worker gets its own cgroup (memory, pids = 1, CPU quota), rlimits and a hand-assembled seccomp-BPF filter (no exec, fork, sockets, ptrace, file writes or signals to other processes). The supervisor enforces a wall-clock deadline, kills and replaces failed workers, and recycles each worker after 200 jobs. Outside the worker container there are no cgroups. On macOS there's no seccomp either, so the pool says what it is enforcing at `/api/sandbox`.

### A job's life (phase 5)

The job id is a hash of the problem *as written* (terms sorted, the student's own letters kept) and of the solver's code (`stepsolve_core.jobs`). Any change to the parser, the solver or SymPy changes every id, so stale answers are never served and nothing needs flushing.

1. **Cache:** the API looks in Redis, then Postgres. A hit answers at once (`"cache": "redis"`).
2. **Create:** on a miss, the API creates the job in DynamoDB with a conditional write. Only the first request for a problem creates it; a retry, or another student with the same problem, joins that job. Past 50 queued jobs, new ones get 503 (backpressure).
3. **Queue:** the job goes to SQS. The API waits up to 2 s for the answer. If it isn't ready, the API answers 202 with `/api/jobs/<id>`, which the browser polls.
4. **Claim:** a worker receives the job and claims it in DynamoDB, again conditionally, so a duplicate delivery never runs twice. It solves the job in the sandbox, then writes Postgres, Redis and DynamoDB, and only then deletes the message.
5. **Failures:**
   - A worker that dies mid-job never deletes the message, so SQS hands it out again after 30 s and the next worker takes over the lapsed claim.
   - A sandbox crash is retried at once.
   - Running out of time or memory is a final answer, cached for an hour.
   - After 3 deliveries SQS moves a job to the dead-letter queue, and the student gets an error instead of waiting.

Locally, [ElasticMQ](https://github.com/softwaremill/elasticmq) stands in for SQS and DynamoDB Local for DynamoDB (`compose.yaml`). Tests run on moto by default, and on the stand-ins under `make queue-test`. Solving is rate limited to 30 requests a minute per IP (Redis).

## Layout

| Path | What |
|---|---|
| `packages/core` | Parser, canonicalizer, SymPy bridge, LaTeX printer; `solve/`: methods and the verifier |
| `packages/jobs` | Solve jobs: SQS queue, DynamoDB job state, Redis + Postgres solution cache, schema migrations |
| `packages/sandbox` | The sandboxed prefork pool: rlimits, seccomp, cgroups v2, supervisor |
| `services/api` | FastAPI app (`/api/healthz`, `/api/readyz`, `/api/solve`, `/api/jobs/<id>`, `/api/sandbox`), rate limits |
| `services/worker` | Runs the pool, fed from SQS; heartbeat for readiness |
| `golden/typed.json` | Typed golden set: input, kind, methods that must verify, expected answer |
| `web` | React + TypeScript frontend (Vite) |
| `compose.yaml` | Local stack |
| `deploy/` | What runs on the EC2 instance: `compose.prod.yaml`, `deploy.sh`, nightly `backup.sh` |
| `infra/` | Terraform: VPC, EC2, CloudFront, S3, ECR, SSM secrets, GitHub OIDC role, budget, SQS + DynamoDB + dead-letter alarm (`queue.tf`); `bootstrap/` makes the state bucket |
| `.github/workflows/` | `ci.yml` (lint, tests, sandbox, smoke, terraform) and `deploy.yml` (images → ECR, web → S3, SSM restart, smoke test) |
| `scripts/smoke.sh` | Waits for readiness, then solves a problem end to end |
| `scripts/bench_solve.py` | End-to-end timings over the golden set: misses, then cache hits |
