#!/bin/sh
# Backup diário do PostgreSQL: pg_dump -Fc -> criptografa com age -> envia ao bucket S3-compatível.
# Retenção: 7 diários + 4 semanais (o de domingo é copiado para weekly/).
#
# Variáveis (via .env.prod): PGHOST PGUSER PGPASSWORD PGDATABASE (padrão do compose),
#   BACKUP_AGE_RECIPIENT  chave PÚBLICA age (age1...). A chave privada NÃO fica neste servidor
#                         nem no servidor de backup: guarde-a em outro lugar (cofre do dono).
#   BACKUP_RCLONE_REMOTE  destino rclone, ex.: backup:acai-familia-backups
#                         (configure o remote por RCLONE_CONFIG_BACKUP_* no .env.prod)
set -eu

: "${BACKUP_AGE_RECIPIENT:?defina BACKUP_AGE_RECIPIENT (chave pública age)}"
: "${BACKUP_RCLONE_REMOTE:?defina BACKUP_RCLONE_REMOTE}"

DIA="$(date -u +%Y%m%d)"
DOW="$(date -u +%u)" # 7 = domingo
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ARQ="acai-${DIA}.dump.age"

# O dump nunca toca o disco sem criptografia: pg_dump | age > arquivo.
pg_dump -Fc --no-owner --no-privileges | age -r "$BACKUP_AGE_RECIPIENT" -o "$TMP/$ARQ"
# Dump vazio/truncado não vira "backup": sanidade mínima de tamanho.
TAM="$(wc -c <"$TMP/$ARQ")"
if [ "$TAM" -lt 1024 ]; then
  echo "backup suspeito (${TAM} bytes); abortando" >&2
  exit 1
fi

rclone copyto "$TMP/$ARQ" "$BACKUP_RCLONE_REMOTE/daily/$ARQ"
if [ "$DOW" = "7" ]; then
  rclone copyto "$TMP/$ARQ" "$BACKUP_RCLONE_REMOTE/weekly/$ARQ"
fi

# Retenção: mantém os N mais novos (o nome tem a data, então ordenar por nome basta).
podar() {
  pasta="$1"
  manter="$2"
  rclone lsf "$BACKUP_RCLONE_REMOTE/$pasta" --files-only | sort | head -n "-$manter" |
    while read -r antigo; do
      [ -n "$antigo" ] && rclone deletefile "$BACKUP_RCLONE_REMOTE/$pasta/$antigo"
    done
}
podar daily 7
podar weekly 4

echo "backup ok: $ARQ (${TAM} bytes)"
