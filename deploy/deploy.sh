#!/bin/sh
# Roda NO servidor (chamado pelo deploy.yml via SSH): pull -> migrate -> sobe api e worker ->
# espera /ready -> se não ficar verde, volta para a tag anterior.
#
# Uso: deploy.sh <tag>   (executar dentro do diretório da aplicação, onde estão deploy/ e .tag_atual)
set -eu

NOVA="${1:?uso: deploy.sh <tag>}"
COMPOSE="docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod"
ANTERIOR="$(cat .tag_atual 2>/dev/null || true)"

export TAG="$NOVA"
$COMPOSE pull api worker migrate
# Migration só aditiva (expand/contract): a versão anterior segue funcionando com o banco novo.
$COMPOSE run --rm migrate
$COMPOSE up -d --remove-orphans api worker caddy

pronto() {
  # O healthcheck do container já consulta /ready; aqui esperamos ele ficar `healthy`.
  i=0
  while [ "$i" -lt 30 ]; do
    estado="$($COMPOSE ps --format '{{.Service}} {{.Health}}' api | awk '{print $2}' | head -n1)"
    [ "$estado" = "healthy" ] && return 0
    i=$((i + 1))
    sleep 5
  done
  return 1
}

if pronto; then
  echo "$NOVA" >.tag_atual
  echo "deploy ok: $NOVA (anterior: ${ANTERIOR:-nenhuma})"
  exit 0
fi

echo "/ready não ficou verde com $NOVA" >&2
if [ -n "$ANTERIOR" ]; then
  echo "voltando para $ANTERIOR" >&2
  export TAG="$ANTERIOR"
  $COMPOSE up -d api worker
fi
exit 1
