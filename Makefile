.PHONY: setup check test lint web-check up down smoke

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

check: lint test web-check   ## Everything CI runs except the Compose smoke test

up:               ## Start the local stack (Postgres, Redis, API, worker)
	@docker info >/dev/null 2>&1 || { echo "Docker isn't running. Start OrbStack (open -a OrbStack) or Docker Desktop, then retry." >&2; exit 1; }
	docker compose up -d --build

down:
	docker compose down

smoke: up         ## Start the stack and wait until /api/readyz is ready
	scripts/smoke.sh
