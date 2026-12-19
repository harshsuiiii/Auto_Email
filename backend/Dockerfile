# syntax=docker/dockerfile:1.7
# Backend image: one build, two targets.
#   dev  — source mounted from the host, hot reload, dev dependencies installed
#   prod — source baked in, runs as an unprivileged user, no dev dependencies
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH"
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app

FROM base AS dev
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY . .
RUN uv sync --frozen
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

FROM base AS prod
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev \
    && useradd --create-home --uid 10001 mailpilot \
    && chown -R mailpilot /app
USER mailpilot
EXPOSE 8000
# Override CMD per service: api (default), worker, beat. See docs/deployment.md.
# X-Forwarded-For is not trusted: anyone can send it, and the login limit counts per address.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
