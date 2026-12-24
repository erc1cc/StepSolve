.PHONY: setup check test lint web-check web up down smoke sandbox-test infra-check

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

web:              ## Run the UI at http://localhost:5173 (needs `make up` for the API)
	cd web && npm run dev

check: lint test web-check   ## Everything CI runs except the Compose smoke test

up:               ## Start the local stack (Postgres, Redis, API, worker)
	@docker info >/dev/null 2>&1 || { echo "Docker isn't running. Start OrbStack (open -a OrbStack) or Docker Desktop, then retry." >&2; exit 1; }
	docker compose up -d --build

down:
	docker compose down

smoke: up         ## Start the stack, wait until ready, then solve a problem through it
	scripts/smoke.sh

sandbox-test:     ## Abuse tests inside the worker image: seccomp, rlimits and cgroups all on
	@docker info >/dev/null 2>&1 || { echo "Docker isn't running. Start OrbStack (open -a OrbStack) or Docker Desktop, then retry." >&2; exit 1; }
	docker build -q --target test -t stepsolve-sandbox-test -f services/worker/Dockerfile .
	docker run --rm --cgroupns=private --cap-drop=ALL \
		--cap-add=SYS_ADMIN --cap-add=SETUID --cap-add=SETGID --cap-add=CHOWN \
		stepsolve-sandbox-test

infra-check:      ## Terraform fmt + validate (no AWS calls, no state)
	terraform -chdir=infra fmt -check -recursive
	terraform -chdir=infra init -backend=false -input=false >/dev/null
	terraform -chdir=infra validate
	terraform -chdir=infra/bootstrap init -backend=false -input=false >/dev/null
	terraform -chdir=infra/bootstrap validate
	bash -n deploy/deploy.sh deploy/backup.sh infra/user_data.sh
