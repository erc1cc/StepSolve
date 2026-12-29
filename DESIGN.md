# StepSolve: design

This design was agreed on 2026-12-21. It is the source of truth for what gets built. Change it here first, then build.

## What it is

StepSolve is a desktop web app. A student enters a single-variable calculus or intro linear algebra problem by **typing, photo/screenshot, or voice**, then confirms it. StepSolve offers **2–4 techniques, each checked step by step by SymPy**. The student picks one and walks through it.

## Input

| Path | How |
|---|---|
| Typed | MathLive editor (live LaTeX like Desmos), with a palette for ∫, limits and matrices |
| Photo / screenshot | Claude Haiku 5.5 reads the image. A self-hosted open-source image-to-LaTeX model on Lambda is the backup when Claude is over budget or down: on the 50 test pictures it reads 40, but only 11 of the 20 handwritten ones, so it answers only when very confident (changed in phase 8: a rarely used Lambda must load its model first, which breaks the 3 s target) |
| Phone photo | Cleaned up first (HEIC, EXIF rotation, downscale, contrast). QR handoff opens one camera-only phone page; what it reads shows up on the desktop within a second or two |
| Voice | The browser's own speech recognition while the student talks → LLM → LaTeX. Transcribe, through the API, is kept for browsers without it but is off: AWS's Free plan blocks it (changed in phase 11) |

Every path ends on an **editable confirm screen** in the same MathLive editor. Nothing is solved until the student confirms.

## Solving: "propose, then prove"

1. **Parse and canonicalize** with our own parser into an expression tree, then a normal form (sort commutative terms, rename variables, fold constants). The hash of that form identifies the problem. The solution cache key is the normal form *without* renaming, plus a fingerprint of the solver code: a cached solution's steps are written in the student's own letters, and a solver change must never serve an old answer. (Changed in phase 5.)
2. **Propose** methods: rules on the tree, plus LLM suggestions grounded in RAG examples. The LLM's methods arrive a few seconds after SymPy's, so the "under 2 s" target holds (phase 7).
3. **Prove**: SymPy checks every step of every method. Methods that fail never reach the student. At least one method always comes from SymPy alone, so the app keeps working when the LLM is down or over its spend cap.

RAG corpus: the chapters of OpenStax *Calculus* Vol 1–3 that the solver covers (CC BY-NC-SA 4.0: free use, non-commercial, share-alike; StepSolve is non-commercial) and Hefferon *Linear Algebra* (CC BY-SA 2.5), read from their source files at pinned commits. Every passage carries its source and licence for citations. Embeddings: Amazon Titan Text Embeddings V2, 512 dimensions. (Licence and volumes corrected in phase 7.)

UI: method cards (technique, when to use it, step count, verified badge) → step-by-step walkthrough, with a "why?" note on each step citing its source. Math is drawn by MathLive, which the input needs anyway, rather than KaTeX: one math library instead of two (changed in phase 6). A compare view shows any two methods side by side, marking the lines they share (phase 11).

## Headline engineering

- **Distributed systems**: an SQS job queue with job state in DynamoDB. Idempotency keys (conditional writes), retries, dead-letter queue, backpressure. A Terraform "demo fleet" of Fargate workers shows a queue clearing faster with more machines. It has a queue of its own, for our own test problems only: Fargate allows no cgroups, so its sandbox is weaker (changed in phase 10).
- **Operating systems**: a sandboxed SymPy process pool. Preforked workers, rlimits and cgroups for CPU, memory and time, seccomp, kill-and-replace on overrun, recycling after N jobs.
- **Data engineering**: (1) corpus ingestion → technique tags → embeddings → pgvector; (2) usage events → S3 Parquet → nightly rollup. Events are anonymous and never hold the problem; they wait in Postgres until the nightly job archives and totals each day with DuckDB (phase 9).
- **DSA**: our own parser and canonicalizer.

## Security rules

- User text is **never `eval`'d**. No `sympify` on raw strings; everything goes through our parser.
- LLM output is untrusted. It must be validated JSON, and SymPy checks its steps.
- Uploads are capped and re-encoded (images ≤ 5 MB, audio ≤ 30 s), and never stored: they are sent to Anthropic (images) or AWS (audio) to be read, then dropped. Redis enforces rate limits per IP and per user.

## Data stores

| Store | Job |
|---|---|
| Postgres + pgvector | System of record: problems, verified solutions, methods, users and history, LLM spend; RAG embeddings |
| Redis | Solution cache (canonical hash), rate limits |
| DynamoDB | Job state and idempotency keys, with TTL |
| S3 | Postgres backups, analytics Parquet (400 days) |

## Infrastructure: AWS us-east-2, ≤ $10/month, no Kubernetes

- One small t4g EC2 instance running Docker Compose: API (FastAPI), worker, Postgres + pgvector, Redis. Nightly `pg_dump` to S3.
- Pay-per-use: SQS, DynamoDB, S3, Lambda for OCR, Transcribe, CloudFront for the frontend. Route 53 with a real domain.
- LLM: Claude Haiku 5.5 through the Claude API (Bedrock refuses Anthropic models to new accounts; switchable with one setting), with a **$5/month spend cap enforced in the app** (SymPy-only once it's hit), plus 10 new problems per visitor per hour. Proposals are saved per problem, so a problem asked again costs nothing, even after a solver change.
- AWS Budgets alarms at $8 and $12.
- Terraform for everything, plus GitHub Actions CI/CD.
- Observability: JSON logs and a few metrics in CloudWatch (free tier), and a public `/status` page with p50/p95 latency, cache hit rate, queue depth and verified-method rate, but no visitor or problem counts. No Prometheus or Grafana: `/status` and `make stats` cover it (changed in phase 10).

## Stack

Python 3.13 + FastAPI for the API, worker and pipelines (uv workspace). TypeScript + React (Vite) for the frontend.

## "Fast" targets

| Case | Target |
|---|---|
| Cache hit | methods in < 150 ms p95 |
| Typed, cache miss | method list < 2 s p50; first step < 1 s after a pick |
| Photo / voice | confirm screen < 3 s p50 |

## Tests

- Hypothesis property tests on the canonicalizer: equivalent forms must hash the same, and different problems must not collide.
- **Golden set: the typed problems, 50 pictures and 12 spoken phrases.** Pictures are typeset problems, half of them made to look like phone photos, plus openly licensed handwriting (MathWriting); speech is synthetic voices. That doesn't measure real students' handwriting or speech, and the README says so. (Changed in phase 8.) Each case is scored on **read correctly** (canonical hash matches) and **solved** (expected methods verify).
- Sandbox abuse tests: loops, memory hogs, fork bombs, huge exponents.
- Queue fault tests: a duplicate delivery runs once, a killed worker's job is retried, a poison job goes to the DLQ.
- Playwright end-to-end tests with fake OCR and a fake LLM. k6 load tests run on demand.

## Phases

Each phase is one branch and one PR, with passing tests and a "what to try" note.

1. Repo, tools, Compose skeleton, CI
2. Parser and canonicalizer
3. SymPy-only methods for typed input, in the sandboxed pool
4. First AWS deploy (Terraform, EC2, CloudFront, CI/CD)
5. Job queue (SQS), DynamoDB job state, Redis cache
6. Frontend: MathLive input, method cards, walkthrough
7. Corpus ingestion, RAG, LLM-proposed methods (Claude API; Titan embeddings on Bedrock)
8. Photo and screenshot reading (Claude), QR handoff, voice (Transcribe), self-hosted OCR on Lambda measured against Claude
9. Analytics pipeline
10. `/status`, k6 runs, Fargate demo fleet
11. Compare view; voice through the browser's speech recognition. (The stretch goals, our own HNSW index and a hints mode, were dropped.)
