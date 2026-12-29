.PHONY: setup check test lint web-check web-e2e web up down smoke sandbox-test infra-check queue-test bench llm-eval read-eval voice-eval ocr-eval stats stats-demo stats-local corpus

setup:            ## Install Python and web dependencies
	uv sync --all-packages
	cd web && npm ci

lint:             ## Ruff lint + format check, strict mypy
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy packages services

test:             ## Python unit tests
	uv run pytest -q

web-check:        ## Frontend type-check, tests, build
	cd web && npm run typecheck && npm test && npm run build

web-e2e:          ## Browser tests of the built UI against a fake API (Playwright)
	cd web && npx playwright install chromium >/dev/null && npm run e2e

web:              ## Run the UI at http://localhost:5173 (needs `make up` for the API)
	cd web && npm run dev

check: lint test web-check   ## Everything CI runs except the Compose smoke test

up:               ## Start the local stack (Postgres, Redis, API, worker, AI service)
	@docker info >/dev/null 2>&1 || { echo "Docker isn't running. Start OrbStack (open -a OrbStack) or Docker Desktop, then retry." >&2; exit 1; }
	docker compose up -d --build

down:
	docker compose down

smoke: up         ## Start the stack, wait until ready, then solve a problem through it
	scripts/smoke.sh

queue-test: up     ## Queue fault tests against the local stand-ins (ElasticMQ, DynamoDB Local) and Postgres
	JOBS_TEST_SQS=http://localhost:9324 JOBS_TEST_DYNAMODB=http://localhost:8001 \
	TEST_DATABASE_URL=postgresql://stepsolve:stepsolve@localhost:5433/stepsolve \
		uv run pytest -q packages/jobs packages/rag services/ai services/worker/tests/test_worker.py \
			services/api/tests/test_job_service.py

bench: up         ## Time every golden problem through the stack, then again from the cache
	uv run python scripts/bench_solve.py

llm-eval:         ## Ask the real model (Claude API key) about the golden problems; costs ~$0.10
	uv run python scripts/llm_eval.py

read-eval:        ## Score Claude on the image golden set (Claude API key); costs ~$0.02
	uv run python scripts/read_eval.py claude

voice-eval:       ## Score speech end to end: macOS voices, Transcribe, Claude (AWS login + API key); ~$0.03
	uv run python scripts/voice_eval.py

ocr-eval:         ## Score the self-hosted image reader inside its Lambda image; free
	docker build -q -t stepsolve-ocr services/ocr
	mkdir -p .ocr-model
	docker run --rm -v "$(CURDIR)/.ocr-model:/out" --entrypoint cp stepsolve-ocr -r /opt/model/. /out/
	MODEL_DIR=.ocr-model uv run --with-requirements services/ocr/requirements.txt \
		python scripts/read_eval.py open-source

stats:            ## How the live site is being used, last 7 days (AWS login); DAYS=30 for more
	uv run python -m stepsolve_analytics.report --days $(or $(DAYS),7)

stats-demo:       ## The same report over made-up data
	uv run python -m stepsolve_analytics.report --demo

stats-local:      ## The same report for the local stack, today included (needs `make up`)
	DATABASE_URL=postgresql://stepsolve:stepsolve@localhost:5433/stepsolve ANALYTICS_DIR=.analytics/local \
		uv run python -m stepsolve_analytics.nightly --with-today
	uv run python -m stepsolve_analytics.report --dir .analytics/local

# One visitor per address is limited to 30 solves a minute, so a flood from one machine
# needs that lifted, and AI requests off. The last line puts the usual limits back.
load:             ## Load test the local stack with k6: how many problems a second it takes (~2 min)
	RATE_LIMIT_SOLVE=10000000 RATE_LIMIT_POLL=10000000 RATE_LIMIT_AI=0 $(MAKE) up
	scripts/smoke.sh >/dev/null
	-docker run --rm --network stepsolve_default -v "$(CURDIR)/loadtest:/loadtest:ro" \
		-v "$(CURDIR)/golden:/golden:ro" grafana/k6:2.4.0 run --quiet /loadtest/solve.js
	docker compose up -d api

fleet-demo-local: up ## Do more solver machines clear a queue faster? Containers on this computer; free
	uv run python scripts/fleet_demo.py --local

fleet-on:         ## Phase 10: create the demo fleet on AWS (asks first); costs nothing until fleet-demo
	git fetch -q origin main
	terraform -chdir=infra apply -var demo_fleet_tag=$$(git rev-parse origin/main)

fleet-demo:       ## The same on AWS Fargate, 1 machine then 4 (after fleet-on); a few cents
	uv run python scripts/fleet_demo.py

fleet-off:        ## Remove the demo fleet (asks first)
	terraform -chdir=infra apply

corpus:           ## List the textbook passages the full corpus would load (downloads the books once)
	uv run python -m stepsolve_rag.ingest --list

sandbox-test:     ## Abuse tests inside the worker image: seccomp, rlimits and cgroups all on
	@docker info >/dev/null 2>&1 || { echo "Docker isn't running. Start OrbStack (open -a OrbStack) or Docker Desktop, then retry." >&2; exit 1; }
	docker build -q --target test -t stepsolve-sandbox-test -f services/worker/Dockerfile .
	docker run --rm --cgroupns=private --cap-drop=ALL \
		--cap-add=SYS_ADMIN --cap-add=SETUID --cap-add=SETGID --cap-add=CHOWN \
		stepsolve-sandbox-test

# Its own data directory, so it never reads (or needs credentials for) the real backend
# that `terraform init -backend-config=backend.hcl` set up in infra/.terraform.
CHECK_DIR := $(CURDIR)/.terraform-check

infra-check:      ## Terraform fmt + validate (no AWS calls, no state)
	terraform -chdir=infra fmt -check -recursive
	TF_DATA_DIR=$(CHECK_DIR)/infra terraform -chdir=infra init -backend=false -input=false >/dev/null
	TF_DATA_DIR=$(CHECK_DIR)/infra terraform -chdir=infra validate
	TF_DATA_DIR=$(CHECK_DIR)/bootstrap terraform -chdir=infra/bootstrap init -backend=false -input=false >/dev/null
	TF_DATA_DIR=$(CHECK_DIR)/bootstrap terraform -chdir=infra/bootstrap validate
	bash -n deploy/deploy.sh deploy/backup.sh infra/user_data.sh
