# StepSolve

Type, photograph or say a calculus or linear algebra problem. StepSolve shows several techniques for solving it, each checked step by step by SymPy, and walks you through the one you pick.

The full design and phase plan are in [DESIGN.md](DESIGN.md).

**Status:** phase 2. The parser and canonicalizer are done; solving arrives in phase 3.

## Run it locally

You need [uv](https://docs.astral.sh/uv/), Node 24 and Docker (OrbStack on a Mac).

```sh
make setup      # Python + web dependencies
make smoke      # start Postgres, Redis, API and worker, wait until ready
cd web && npm run dev   # http://localhost:5173
make check      # lint, type-check, tests, web build
make down
```

See what the parser and canonicalizer make of a problem:

```sh
uv run stepsolve-parse '\int_0^2 x^2\,dx'
uv run stepsolve-parse --json 'x^2 = 4'
uv run python -m stepsolve_core.bench   # parse + canonicalize timings
```

## Layout

| Path | What |
|---|---|
| `packages/core` | Parser (LaTeX/plain text → tree), canonicalizer (tree → normal form → hash), SymPy bridge, LaTeX printer |
| `services/api` | FastAPI app (`/api/healthz`, `/api/readyz`) |
| `services/worker` | Solver worker (phase 1: heartbeat only) |
| `web` | React + TypeScript frontend (Vite) |
| `compose.yaml` | Local stack; also what runs on the production EC2 box |
| `scripts/smoke.sh` | Waits until every dependency reports ready |
