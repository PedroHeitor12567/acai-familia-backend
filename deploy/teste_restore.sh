#!/bin/sh
# Teste de backup/restore do CI: pg_dump -Fc do banco migrado, pg_restore num banco novo e
# `alembic check` limpo nele. Usa a imagem postgres:16 como cliente (mesma versão do servidor).
#
# Env: PG_HOST PG_PORT PG_USER PG_PASSWORD PG_DB (origem, já migrada); DATABASE_URL_BASE
# (ex.: postgresql+asyncpg://acai:acai@localhost:5432) para o alembic check.
set -eu

HOST="${PG_HOST:-localhost}"
PORTA="${PG_PORT:-5432}"
USUARIO="${PG_USER:-acai}"
BANCO="${PG_DB:-acai}"
NOVO="acai_restore_$$"
export PGPASSWORD="${PG_PASSWORD:-acai}"

cliente() {
  docker run --rm --network host -e PGPASSWORD -i postgres:16-alpine "$@"
}

cliente pg_dump -h "$HOST" -p "$PORTA" -U "$USUARIO" -Fc --no-owner --no-privileges "$BANCO" >/tmp/acai.dump
test -s /tmp/acai.dump
cliente createdb -h "$HOST" -p "$PORTA" -U "$USUARIO" "$NOVO"
cliente pg_restore -h "$HOST" -p "$PORTA" -U "$USUARIO" --no-owner --no-privileges -d "$NOVO" </tmp/acai.dump

DATABASE_URL="${DATABASE_URL_BASE:?}/$NOVO" alembic check
echo "restore verificado em $NOVO"
cliente dropdb -h "$HOST" -p "$PORTA" -U "$USUARIO" "$NOVO"
