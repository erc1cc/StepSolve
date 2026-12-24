# StepSolve

Type, photograph or say a calculus or linear algebra problem. StepSolve shows several techniques for solving it, each checked step by step by SymPy, and walks you through the one you pick.

The full design and phase plan are in [DESIGN.md](DESIGN.md).

**Status:** phase 1, the skeleton. The stack runs and reports its own health. Nothing solves yet.

## Run it locally

You need [uv](https://docs.astral.sh/uv/), Node 24 and Docker (OrbStack on a Mac).

```sh
make setup      # Python + web dependencies
make smoke      # start Postgres, Redis, API and worker, wait until ready
cd web && npm run dev   # http://localhost:5173
make check      # lint, type-check, tests, web build
make down
```

## Layout

| Path | What |
|---|---|
| `services/api` | FastAPI app (`/api/healthz`, `/api/readyz`) |
| `services/worker` | Solver worker (phase 1: heartbeat only) |
| `web` | React + TypeScript frontend (Vite) |
| `compose.yaml` | Local stack; also what runs on the production EC2 box |
| `scripts/smoke.sh` | Waits until every dependency reports ready |
