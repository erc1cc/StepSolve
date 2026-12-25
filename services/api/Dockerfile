# Built from the repo root: docker build -f services/api/Dockerfile .
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/
COPY packages/jobs/pyproject.toml packages/jobs/
COPY packages/sandbox/pyproject.toml packages/sandbox/
COPY services/api/pyproject.toml services/api/
COPY services/worker/pyproject.toml services/worker/
RUN uv sync --frozen --no-dev --package stepsolve-api --no-install-workspace
COPY packages/core packages/core
COPY packages/jobs packages/jobs
COPY services/api services/api
RUN uv sync --frozen --no-dev --package stepsolve-api --no-editable

FROM python:3.13-slim
RUN useradd --system --uid 10001 app
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
CMD ["uvicorn", "stepsolve_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
