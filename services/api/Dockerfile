# API, worker and release task. Build from the repository root:
#   docker build -f services/api/Dockerfile -t verify-api .
# The folder layout is kept, because the service reads its migrations, coverage matrix and policy schema by path.
FROM python:3.13-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app/services/api
COPY services/api/pyproject.toml services/api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/api/src ./src
RUN uv sync --frozen --no-dev

FROM python:3.13-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home verify
WORKDIR /app/services/api
COPY --from=build /app/services/api /app/services/api
COPY services/api/migrations ./migrations
COPY services/api/config ./config
COPY docs/spec/contracts /app/docs/spec/contracts
ENV PATH=/app/services/api/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
EXPOSE 8000
CMD ["vv-api"]
