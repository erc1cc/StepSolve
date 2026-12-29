# Built from the repo root: docker build -f services/api/Dockerfile .
# The image also holds the AI service (phase 7), started with
# `python -m stepsolve_ai.main`, and the nightly statistics job (phase 9),
# `python -m stepsolve_analytics.nightly`: so no third image to build and store.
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
RUN uv sync --frozen --no-dev --package stepsolve-api --no-install-workspace && \
    uv sync --frozen --no-dev --package stepsolve-ai --no-install-workspace --inexact && \
    uv sync --frozen --no-dev --package stepsolve-analytics --no-install-workspace --inexact
COPY packages/analytics packages/analytics
COPY packages/core packages/core
COPY packages/jobs packages/jobs
COPY packages/rag packages/rag
COPY services/api services/api
COPY services/ai services/ai
RUN uv sync --frozen --no-dev --package stepsolve-api --no-editable && \
    uv sync --frozen --no-dev --package stepsolve-ai --no-editable --inexact && \
    uv sync --frozen --no-dev --package stepsolve-analytics --no-editable --inexact

FROM python:3.13-slim
RUN useradd --system --uid 10001 app
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
CMD ["uvicorn", "stepsolve_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "65536"]
