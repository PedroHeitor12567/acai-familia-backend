# syntax=docker/dockerfile:1.7
# Uma imagem, três comandos: api (padrão), worker e migrate.
#   api:     python -m app.serve
#   worker:  python -m app.worker
#   migrate: alembic upgrade head   (roda UMA vez por deploy, antes de subir api e worker)

# --- build: instala exatamente o que está no uv.lock -----------------------------------------
FROM python:3.12.8-slim-bookworm AS build

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /srv
COPY pyproject.toml uv.lock ./
# `--frozen`: nunca resolve de novo (o lock é a fonte); sem dependências de desenvolvimento.
RUN uv sync --frozen --no-dev --no-install-project

# --- final: só o ambiente virtual e o código (sem uv, sem ferramentas de build) --------------
FROM python:3.12.8-slim-bookworm

ARG GIT_SHA=dev
ARG APP_VERSION=0.1.0
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    GIT_SHA=${GIT_SHA} \
    APP_VERSION=${APP_VERSION}

WORKDIR /srv
COPY --from=build /opt/venv /opt/venv
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts

RUN useradd --system --uid 10001 --no-create-home appuser
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\",\"8000\")}/health', timeout=2)"]

# Sem `alembic upgrade head` aqui: duas réplicas subindo juntas disputariam a migration.
CMD ["python", "-m", "app.serve"]
