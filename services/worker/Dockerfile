# Built from the repo root: docker build -f services/worker/Dockerfile .
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/analytics/pyproject.toml packages/analytics/
COPY packages/core/pyproject.toml packages/core/
COPY packages/jobs/pyproject.toml packages/jobs/
COPY packages/rag/pyproject.toml packages/rag/
COPY packages/sandbox/pyproject.toml packages/sandbox/
COPY services/ai/pyproject.toml services/ai/
COPY services/api/pyproject.toml services/api/
COPY services/worker/pyproject.toml services/worker/
RUN uv sync --frozen --no-dev --package stepsolve-worker --no-install-workspace
COPY packages/core packages/core
COPY packages/jobs packages/jobs
COPY packages/rag packages/rag
COPY packages/sandbox packages/sandbox
COPY services/worker services/worker
RUN uv sync --frozen --no-dev --package stepsolve-worker --no-editable

# The image that runs. It starts as root only so the delegate can set up per-worker
# cgroups; it then drops to "app" (uid 10001) for good before running any Python of ours.
FROM python:3.13-slim AS runtime
RUN useradd --system --uid 10001 app
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python", "-m", "stepsolve_sandbox.delegate"]
CMD ["python", "-m", "stepsolve_worker.main"]

# make sandbox-test: the abuse tests in this same environment, with nothing skipped.
FROM python:3.13-slim AS test
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --uid 10001 app
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY services services
RUN uv sync --frozen --all-packages
ENV PATH=/app/.venv/bin:$PATH
ENTRYPOINT ["python", "-m", "stepsolve_sandbox.delegate"]
CMD ["pytest", "-q", "-p", "no:cacheprovider", "packages/sandbox", "services/worker"]
