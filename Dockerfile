# syntax=docker/dockerfile:1

# ---- Stage 1: build the frontend -------------------------------------------
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: Python deps (cached unless the lockfile changes) -------------
FROM python:3.12-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

# ---- Stage 3: runtime -------------------------------------------------------
FROM python:3.12-slim
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 STATIC_DIR=/app/static
COPY --from=deps /app/.venv /app/.venv
COPY backend/app ./app
COPY --from=web /web/dist ./static
RUN useradd -r -u 10001 appuser
USER appuser
EXPOSE 8000
# The platform (Railway / Render / Fly) injects $PORT. Client IP is derived from X-Forwarded-For in
# app code (TRUSTED_PROXY_HOPS), so uvicorn's own proxy-header rewriting is deliberately off.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
