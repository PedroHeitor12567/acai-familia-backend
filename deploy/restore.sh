#!/bin/sh
# Restaura um backup criptografado num banco NOVO (nunca por cima do banco em uso).
#
# Uso: restore.sh <arquivo.dump.age | remote:caminho> <banco_destino>
#   AGE_IDENTITY  caminho do arquivo com a chave PRIVADA age (informe só na hora do restore;
#                 ela não fica no servidor).
#   PGHOST PGUSER PGPASSWORD  do servidor PostgreSQL de destino.
#
# Depois: DATABASE_URL=...<banco_destino> alembic check   (deve sair limpo)
set -eu

ORIGEM="${1:?uso: restore.sh <arquivo|remote:caminho> <banco_destino>}"
BANCO="${2:?uso: restore.sh <arquivo|remote:caminho> <banco_destino>}"
: "${AGE_IDENTITY:?defina AGE_IDENTITY (arquivo da chave privada age)}"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

case "$ORIGEM" in
  *:*) rclone copyto "$ORIGEM" "$TMP/backup.dump.age" ;;
  *) cp "$ORIGEM" "$TMP/backup.dump.age" ;;
esac

age -d -i "$AGE_IDENTITY" -o "$TMP/backup.dump" "$TMP/backup.dump.age"

# Banco novo e vazio: recusa restaurar sobre um que já existe.
if psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$BANCO'" | grep -q 1; then
  echo "o banco '$BANCO' já existe; escolha um nome novo" >&2
  exit 1
fi
createdb "$BANCO"
pg_restore --no-owner --no-privileges -d "$BANCO" "$TMP/backup.dump"
echo "restore ok em '$BANCO'. Confira: alembic check e uma contagem de linhas."
