# StepSolve

Type, photograph or say a calculus or linear algebra problem. StepSolve shows several techniques for solving it, each checked step by step by SymPy, and walks you through the one you pick.

The full design and phase plan are in [DESIGN.md](DESIGN.md).

**Status:** phase 11, the last one planned. A problem can be typed, read from a picture or a phone photo, or spoken (see "Pictures and speech"). Typed problems (including definite and double integrals) are solved with SymPy-only methods, each step verified, inside a sandboxed process pool. A language model (Claude Haiku 5.5 on the Claude API), shown the closest worked examples from two open textbooks, then proposes more methods; each is parsed by our own parser and checked step by step in the same sandbox, and only those that pass are added. Every method links to the textbook section that teaches it. The browser shows each verified method as a card and walks through it one step at a time, with "why?" notes, a "try it first" mode, a side-by-side view of any two methods, a math palette, shareable links, recent problems and dark mode. How the site is used is counted anonymously (see "Usage statistics"), and `/status` shows anyone whether it is up and how fast. Jobs travel over SQS with their state in DynamoDB; answers are cached in Redis and kept in Postgres. The AWS deploy (Terraform, GitHub Actions, one EC2 instance behind CloudFront) is in [DEPLOY.md](DEPLOY.md).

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
make web-e2e       # browser tests of the UI against a fake API (Playwright)
make stats-demo    # the usage report over made-up data (make stats: the live site)
make load          # load test the local stack with k6, ~2 min
make fleet-demo-local  # do more solver machines clear a queue faster? free, ~1 min
make corpus        # list the textbook passages the full corpus would load
make llm-eval      # ask the real model (Claude API key) about the golden set; ~$0.10
make read-eval     # score Claude on the 50 test pictures (Claude API key); ~$0.02
make voice-eval    # score speech end to end, macOS voices (AWS login + API key); ~$0.03
make ocr-eval      # score the self-hosted image reader on the same pictures; free
make down
```

## Try it

In the browser: `make up`, then `make web`, and open http://localhost:5173.

- **Enter a problem.** Type into the box the way you would in Desmos (`int`, `sqrt`, `lim`, `/`, `^`, `_`), or use the palette under it, which drops in a template with the cursor in its first slot; Tab moves between slots. Press Enter. The chips are ready-made examples.
- **Or show it a picture:** choose, drop or paste one. **Your phone's camera** shows a QR code; scan it, take a photo, and the problem appears on your computer. **Your voice** listens for up to 30 seconds. Whatever was read lands in the box for you to check; nothing is solved until you press Solve. Locally these use stand-ins that always answer the same, and a phone can't open a localhost link.
- **Pick a method** from the cards on the left (↑ and ↓ move between them). Each shows when it fits, its length and what checked it; the shortest is marked.
- **Walk through it** with Next or → (Back or ←). "Why?" opens a step's explanation; "Show all" lists every step. **Try it first** hides each result, and the answer, until you've worked it out.
- **Compare two** (above the cards) puts two methods side by side: which is shorter, every step of each, and the lines they have in common. With "Try it first" on, the results stay hidden until you ask.
- **The address bar** holds the problem: refresh, back and forward, and a copied link all reopen it. Your last 10 problems stay under **Recent** (in this browser only). The top bar switches between automatic, light and dark.
- **AI-suggested methods** arrive a second or so after the rest, marked "Suggested by AI". Locally the model is a stand-in with answers for a few of the chips (∫ x eˣ dx, ∫₀^π x sin x dx, x + y = 3, x − y = 1), and a deliberately wrong guess for anything else, which the check throws out (see "Methods that didn't apply"). The textbook search uses two bundled sections, so the citation links work offline. Production uses Claude Haiku 5.5 over the full chapters (DEPLOY.md, Phase 7).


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

### AI-proposed methods (phase 7)

1. **Ask:** a new problem of a kind the model can take (integrals, derivatives, limits, equations, systems) is solved as above, saved with `"more": "pending"`, and the worker puts a request on a second queue, `stepsolve-ai`. Each visitor gets 10 such problems an hour; a problem already solved costs nothing.
2. **Retrieve:** the AI service (`services/ai`) embeds the problem (Titan, cached in Redis) and takes the 4 closest passages about that kind of problem from the textbook corpus in pgvector, worked examples first.
3. **Propose:** Claude Haiku 5.5 is shown the problem, the methods already found and those passages, and answers in a strict JSON schema: one or two methods, each a list of steps in LaTeX. The proposal is saved under the problem as written, so a solver change re-checks it without a new call. Spending is recorded per month, and past `LLM_MONTHLY_CAP_USD` there are no calls.
4. **Check:** the proposal goes back to the jobs queue as a `check` job. In the sandbox, every step is parsed by our own parser (no `sympify`, no `\text`) and checked by the same verifier as SymPy's methods, against SymPy's own answer (`stepsolve_core.solve.proposal`). Methods that pass join the stored solution with the passage they follow; the rest are listed with the step that failed. The browser polls once a second until `more` is `done`.

The corpus (`packages/rag`): the chapters of OpenStax *Calculus* (CNXML and MathML) and Hefferon's *Linear Algebra* (LaTeX) that the solver covers, read at pinned commits and split into 806 passages: worked examples, rules and explanations. Each is tagged by rules on its section and title with the problem kinds and solver methods it is about, which is also how each SymPy method finds the passage it cites.

### Pictures and speech (phase 8)

Neither pictures nor recordings are ever stored, and the student always sees what was read before it is solved.

- **Pictures** are decoded once, stripped of metadata, shrunk to 1568 px and sent to Claude Haiku 5.5, which returns up to six problems in LaTeX. Each goes through our own parser, so the page can say when the solver can't take one.
- **Phone handoff:** the QR code holds a random code, valid for 10 minutes and kept in Redis. The phone can only send photos with it; reading the result takes a second secret that only the computer has.
- **Speech** is turned into words by the browser's own speech recognition (Chrome, Edge, Safari), words appearing as they are heard; the API then has Claude write them as LaTeX (`/api/read/speech`). StepSolve never receives the sound, but the browser may send it to its maker's service (Chrome uses Google's), and the page says so. Recordings stop at 30 seconds.
- **Speech in other browsers**, such as Firefox, can stream over a WebSocket to the API and on to Amazon Transcribe, up to `VOICE_MONTHLY_CAP_MIN` minutes a month. That is off in production, because AWS's Free plan blocks Transcribe; those visitors are told which browsers work.
- **Backup reader:** when Claude is over its monthly cap or down, pictures go to an open-source model ([Pix2Text MFR 1.5](https://huggingface.co/breezedeus/pix2text-mfr-1.5), MIT) in a Lambda (`services/ocr`), if it is set up. It is used only when its confidence is at least 0.98.

**How well does it read?** `golden/images` has 50 pictures: 15 clean screenshots, 15 typeset problems made to look like phone photos, and 20 formulas in real handwriting. The open-source model reads 14, 15 and 11 of them correctly (40 of 50). That is why it is only the backup: it handles print well but handwriting poorly, reads one formula per picture, and is often sure of its mistakes. With the 0.98 cutoff it answered 30 of the 50 pictures, all correctly, though the cutoff was chosen on those same pictures.

**What isn't measured:** real students' homework photos, real phone cameras, and real people speaking. The photos are simulated; the handwriting was written on touchscreens, copying a displayed formula, from Google's [MathWriting](https://arxiv.org/abs/2404.10690) (CC BY-NC-SA 4.0); the speech test (`make voice-eval`) uses macOS's synthetic voices and Transcribe, so it says nothing about the browsers' own recognition. Expect real use to go worse than these scores.

### Usage statistics (phase 9)

Which kinds of problem, ways of entering them and methods get used, and how fast and how often answers come. `make stats` prints the report for the live site, `make stats-demo` the same report over made-up data.

1. **Record.** The page, the API and the worker each note small events, such as "a derivative was solved, 0.8 s, from the cache". `stepsolve_jobs/events.py` lists everything that can be stored: choices from fixed lists, method ids, bounded numbers. **Never the problem, an IP address, or anything typed.** The page's events carry a random id kept only in its memory, so it is gone on a refresh; there are no cookies, and a browser that sends Global Privacy Control or Do Not Track reports nothing. The API saves events from a background thread, so a student never waits for one, and a failure to save is ignored.
2. **Archive.** Every night a job writes each finished day (UTC) to S3 as one Parquet file, totals *that file* with DuckDB, and saves the totals to Postgres (`daily_stats`). A missed night is made up the next time, and running a day again replaces it, so nothing is counted twice. Events leave Postgres after 30 days, and only once archived; the files are kept 400 days.
3. **Report.** `make stats` copies the files from S3 and runs the same queries on your computer, over the whole period.

The tests compare the SQL's totals with the same sums worked out in plain Python over made-up events.

**What the numbers can't say.** "Solved unedited", for pictures and speech, is only a hint at how well they are read: a student may miss a mistake, or edit something that was read correctly. A visit is one page load, not one person. Anyone can send made-up page events (limited to 60 batches a minute per address), so treat the numbers as a guide.

### Status page and load tests (phase 10)

**`/status`** says which parts are working, how many problems are waiting, how long answers take, how often one was already saved, and how many AI methods pass the check. The figures come from the server's own events, not the page's, which anyone could make up. A figure resting on fewer than 20 samples shows "Not enough yet". Visitor and problem counts are left out on purpose. If the server stopped waiting for an answer after 2 seconds, the real time is unknown, so the page says "over 2 s".

**`make load`** sends problems to the local stack at rising speeds and prints where it stops keeping up. It refuses to run against anything but a local stack. On an 8-core Mac it kept its targets up to 800 already-solved problems a second and 40 new ones. **The live server is a t4g.micro, far smaller, and has not been load tested**; expect much less of it. Each visitor is also limited to 30 solves a minute there.

**The demo fleet** gives the same number of new problems to one solver machine and then to four. `make fleet-demo-local` uses containers limited to one CPU each; there, four machines cleared 200 problems 3.4 times faster than one. `make fleet-demo` does it on AWS Fargate ([DEPLOY.md](DEPLOY.md), Phase 10). Fargate doesn't allow the permission that sets up cgroups, so its sandbox has rlimits, seccomp and the wall-clock limit, but no per-worker memory cgroup. The fleet therefore only ever gets our own test problems, on its own queue and table, and its permissions reach nothing else.

## Layout

| Path | What |
|---|---|
| `packages/core` | Parser, canonicalizer, SymPy bridge, LaTeX printer; `solve/`: methods and the verifier |
| `packages/jobs` | Solve jobs: SQS queue, DynamoDB job state, Redis + Postgres solution cache, schema migrations |
| `packages/analytics` | Usage statistics: events to Parquet, daily totals (DuckDB), the nightly job and the report |
| `packages/sandbox` | The sandboxed prefork pool: rlimits, seccomp, cgroups v2, supervisor |
| `services/api` | FastAPI app (`/api/healthz`, `/api/readyz`, `/api/solve`, `/api/jobs/<id>`, `/api/sandbox`, `/api/read/image`, `/api/read/speech`, `/api/read/voice`, `/api/handoff`, `/api/events`, `/api/status`), rate limits |
| `services/worker` | Runs the pool, fed from SQS; heartbeat for readiness; sends AI requests, runs check jobs, adds citations |
| `packages/rag` | Textbook corpus: OpenStax and Hefferon readers, technique tags, embeddings, pgvector search |
| `services/ai` | AI service: reading pictures and speech, retrieval, Claude Haiku 5.5 on the Claude API (structured outputs), the monthly spend cap |
| `services/ocr` | The backup image reader: an open-source model on ONNX Runtime, as a Lambda image |
| `golden/images.json`, `golden/images/` | Image golden set: 50 pictures and the problem in each (made by `scripts/make_images.py`) |
| `golden/spoken.json` | Spoken golden set: 12 phrases and the problem each means |
| `golden/typed.json` | Typed golden set: input, kind, methods that must verify, expected answer |
| `web` | React + TypeScript frontend (Vite): `src/components/` (method cards, walkthrough, palette), pure logic in `src/walkthrough.ts` and `src/prefs.ts`, Playwright tests in `e2e/` |
| `compose.yaml` | Local stack |
| `deploy/` | What runs on the EC2 instance: `compose.prod.yaml`, `deploy.sh`, nightly `backup.sh` |
| `infra/` | Terraform: VPC, EC2, CloudFront, S3, ECR, SSM secrets, GitHub OIDC role, budget, SQS + DynamoDB + dead-letter alarm (`queue.tf`), the optional backup reader (`ocr.tf`), the optional demo fleet (`fleet.tf`); `bootstrap/` makes the state bucket |
| `.github/workflows/` | `ci.yml` (lint, tests, sandbox, smoke, terraform) and `deploy.yml` (images → ECR, web → S3, SSM restart, smoke test) |
| `loadtest/solve.js` | `make load`: the k6 load test |
| `scripts/fleet_demo.py` | `make fleet-demo`, `make fleet-demo-local`: one solver machine against several |
| `scripts/smoke.sh` | Waits for readiness, then solves a problem end to end |
| `scripts/bench_solve.py` | End-to-end timings over the golden set: misses, then cache hits |
| `scripts/read_eval.py`, `scripts/voice_eval.py` | `make read-eval`, `make ocr-eval`, `make voice-eval`: how often pictures and speech are read correctly |
| `scripts/llm_eval.py` | `make llm-eval`: how many of the real model's proposed methods pass the check, and the cost |
