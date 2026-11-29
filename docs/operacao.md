# Runbook de operação

Produção = uma VPS com Docker Compose + Caddy (HTTPS automático). Arquivos em `deploy/`.
Tamanho inicial: 1 API + 1 worker + 1 Redis + 1 PostgreSQL (a Fase 6 deixa tudo pronto para N
réplicas da API e N workers, mas não exige).

```
internet ──443──> caddy ──> api ─┬─> db (PostgreSQL)      rede interna `dados`
                                 └─> redis                (sem porta publicada no host)
                          worker ─┬─> db, redis, Meta, Gemini
```

Convenções dos comandos abaixo (no servidor, dentro do diretório da aplicação):

```sh
C="docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod"
```

## 1. Primeira instalação

1. Servidor com Docker e Compose; portas 80 e 443 liberadas (e **só** elas).
2. DNS do `DOMINIO` apontando para o IP do servidor (a Meta exige HTTPS público no webhook).
3. `cp deploy/.env.prod.example deploy/.env.prod` e preencher **todos** os valores (o compose
   recusa subir sem senha de banco/Redis). Gere segredos com
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
4. `docker login ghcr.io` (token com `read:packages`), depois:
   ```sh
   $C pull && $C run --rm migrate && $C up -d
   ```
5. Primeiro administrador: `$C run --rm -it api python -m scripts.create_admin`.
6. Configurar o backup (seção 5) e o `TRUSTED_PROXIES` com a sub-rede da rede `web`
   (`docker network inspect <projeto>_web`).

A API **não sobe** em produção sem `REDIS_URL`, `ALLOWED_HOSTS`, `METRICS_TOKEN` (com métricas
ligadas), `SECRET_KEY` real, CORS sem `*`/`localhost`, `TRUSTED_PROXIES` sem `*` e, com o bot
ligado, os segredos da Meta/Gemini. O erro aparece no log do container.

## 2. Deploy

Normal: GitHub Actions > **Deploy** (manual ou por tag `v*`). Exige aprovação do Environment
`production`. O fluxo: publica a imagem no GHCR, envia `deploy/`, roda `deploy/deploy.sh <tag>`
no servidor (pull → `migrate` → sobe `api`/`worker`/`caddy` → espera `healthy`) e faz o *smoke
test* (`/health`, `/ready`, `401` em rota protegida, `404` em `/metrics`).

**Se o `/ready` não ficar verde em ~2,5 min, o script volta sozinho para a tag anterior**
(guardada em `.tag_atual`) e o job falha.

Manual, se o Actions estiver fora:

```sh
export TAG=v1.2.3 && sh deploy/deploy.sh "$TAG"
```

### Política de migrations sem parada (expand/contract)

Durante o deploy a versão antiga do código roda contra o banco já migrado. Por isso toda
migration é **aditiva**: coluna nova nullable ou com default, tabela nova, índice novo. Remover
ou renomear coluna exige **duas releases**: (1) o código para de usar, (2) a migration remove.
Toda migration tem `downgrade`, testado no CI (`0012 → 0010 → head`).

### Nota de release da Fase 6

Os refresh tokens emitidos antes da Fase 6 não existem na tabela `refresh_tokens` e deixam de
valer: **todos os usuários relogam uma vez**. O `POST /auth/alterar-senha` passou a devolver
**200 com um par de tokens novo** (antes 204): o front precisa guardá-lo. O front também deve
fazer *single-flight* do `POST /auth/refresh` (duas abas com o mesmo refresh derrubam a sessão).

## 3. Rollback

Automático no deploy (acima). Manual:

```sh
cat .tag_atual                       # versão em produção
export TAG=<tag anterior> && $C up -d api worker
```

Como as migrations são aditivas, voltar a imagem é seguro; **não** rode `alembic downgrade` em
produção sem necessidade. Se precisar (migration ruim): `$C run --rm migrate alembic downgrade -1`
e só depois volte a imagem.

## 4. Segredos

| Segredo | Como rotacionar | Efeito |
|---|---|---|
| `SECRET_KEY` | trocar no `.env.prod`, `$C up -d api worker` | **derruba todas as sessões** (access e refresh deixam de validar); todos relogam. Aceitável. |
| Token da Meta (`WHATSAPP_ACCESS_TOKEN`) | gerar novo token permanente do usuário de sistema, trocar, `$C up -d worker` | enquanto o antigo valer, nada muda; com o token expirado/errado o bot não responde (seção 6) |
| `WHATSAPP_APP_SECRET` / `WHATSAPP_VERIFY_TOKEN` | trocar no painel da Meta **e** no `.env.prod`, `$C up -d api` | webhook devolve 403 entre uma troca e a outra: faça as duas juntas |
| `GEMINI_API_KEY` | trocar, `$C up -d worker` | sem efeito para o cliente |
| `POSTGRES_PASSWORD` / `REDIS_PASSWORD` | trocar no `.env.prod`; para o Postgres, também `ALTER USER acai PASSWORD '...'` antes de reiniciar | reinício de `api`/`worker` |
| `METRICS_TOKEN` | trocar e atualizar o scraper | só o Prometheus é afetado |

## 5. Backup e restore

**Backup diário** (`deploy/backup.sh`): `pg_dump -Fc` → criptografado com `age` **antes** de sair
do servidor → bucket S3-compatível (R2/Backblaze/S3). Retenção: 7 diários + 4 semanais (o de
domingo vai para `weekly/`). Agende no cron do host:

```sh
15 3 * * *  cd /opt/acai && docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod --profile backup run --rm backup >> /var/log/acai-backup.log 2>&1
```

- `BACKUP_AGE_RECIPIENT` é a chave **pública** (`age-keygen` gera o par). A **privada fica com o
  dono, fora do servidor da aplicação e fora do bucket**. Sem ela o backup não abre.
- Decisão em aberto: **qual bucket** e **quem guarda a chave privada** (preencher aqui).

**Restore** (sempre num banco NOVO, nunca por cima do em uso):

```sh
AGE_IDENTITY=/caminho/chave-privada.txt PGHOST=db PGUSER=acai PGPASSWORD=... \
  sh deploy/restore.sh backup:acai-familia-backups/daily/acai-20261129.dump.age acai_restaurado
DATABASE_URL=postgresql+asyncpg://acai:...@db/acai_restaurado alembic check   # deve sair limpo
```

Para trocar a aplicação para o banco restaurado, aponte o `DATABASE_URL` e suba `api`/`worker`.
Redis não precisa de restore: guarda só contadores e avisos recriáveis.

**Teste de restore**: o CI faz `pg_dump` do banco migrado → `pg_restore` num banco novo →
`alembic check` (`deploy/teste_restore.sh`) a cada PR.
**Último teste real, com o bucket e a chave de produção: _não realizado ainda_.** Faça antes de
entrar em produção e registre aqui a data: `____/____/______`.

## 6. Incidentes

### Fila do bot parada (mensagens `recebida` envelhecendo)

Sintomas: `GET /bot/status` com `fila_pendente > 0` e `mais_antiga_s` crescendo, ou
`worker_ativo = false`.

1. `$C ps worker` e `$C logs --tail 100 worker` (logs JSON; filtre por `"nivel":"ERROR"`).
2. Worker fora: `$C up -d worker`. Nada se perde: a fila é a tabela `whatsapp_mensagens`.
3. Mensagem `processando` há mais de `BOT_WORKER_TIMEOUT_S` (120 s) volta sozinha para a fila; após
   `BOT_WORKER_MAX_TENTATIVAS` (3) vira `falhou` (`tentativas_esgotadas`) e o painel recebe o
   aviso `falha_processamento`. Reprocessar à mão: o cliente manda de novo, ou o atendente lança
   a comanda.
4. Uma mensagem presa **bloqueia só as seguintes do mesmo número** (ordem por cliente).
5. Reprocessar a comanda nunca a duplica: se a mensagem já tem `comanda_id`, só a confirmação é
   reenviada.

### Gemini fora ou erro de cota

O bot passa o cliente ao atendente (`humano`) e o painel recebe `falha_gemini`/`teto_gemini`.
Confira `gemini_chamadas_total{resultado}` e a cota na conta do Google. O teto diário
(`BOT_GEMINI_MAX_DIA`) está no Redis e **não zera ao reiniciar a API**. Para liberar mais hoje:
suba `BOT_GEMINI_MAX_DIA` e reinicie `api`/`worker` (a chave do dia é `...:gemini:AAAA-MM-DD`).

### Redis fora do ar

| Componente | Comportamento |
|---|---|
| Login e `/auth/refresh` | limite em memória por réplica (loga `ERROR`); o login segue |
| Limitador do bot | memória local |
| **Teto do Gemini** | **fail-closed**: bot passa tudo para o atendente (protege o custo) |
| SSE | sem tempo real entre réplicas; o painel segue válido por `GET /comandas?origem=whatsapp&status=aberta` |
| `/ready` | 503 (o deploy não conclui) |
| `worker_ativo` em `/bot/status` | `null` |

Ação: `$C up -d redis` (o volume `redisdata` tem `appendonly`, o teto do dia sobrevive). Sessões
**não** dependem do Redis (ficam no PostgreSQL).

### Token da Meta expirado ou inválido

Sintoma: `whatsapp_envios_total{resultado="falha"}` subindo, mensagens com `resposta_status =
falhou`, aviso `falha_envio` no painel (as comandas são criadas normalmente). Gere um token
permanente (usuário de sistema), troque `WHATSAPP_ACCESS_TOKEN`, `$C up -d worker`.

### Número da Meta bloqueado/limitado

Os envios falham como acima. Veja o status do número no WhatsApp Manager. Enquanto isso o
atendimento é manual: o painel continua listando comandas; defina `BOT_ATIVO=false` para o
webhook seguir gravando e ignorando mensagens sem responder.

### Reuso de refresh token detectado

`refresh_reuso_total > 0` e auditoria `reuso_refresh_detectado`: um token já usado foi reapresentado
(token roubado ou duas abas sem *single-flight*). A família inteira foi revogada; o usuário relogar
resolve. Investigue se repetir para o mesmo usuário (troque a senha dele).

### Criar ou redefinir o administrador

```sh
$C run --rm -it api python -m scripts.create_admin
```

E-mail novo cria o admin; e-mail existente **redefine a senha, reativa e revoga todas as sessões**
(auditado como `redefinir_senha_via_script`).

### Retenção LGPD à mão

O worker já anula o texto das mensagens mais antigas que `BOT_RETENCAO_DIAS` a cada
`MANUTENCAO_INTERVALO_MIN`. Manual: `$C run --rm api python -m scripts.limpar_mensagens_bot`.

## 7. Observabilidade

- **Logs**: JSON, um por linha (`ts`, `nivel`, `logger`, `msg`, `request_id`, `usuario_id`, e no
  acesso `metodo`, `rota` (template), `status`, `duracao_ms`). Sem token, senha, e-mail, número ou
  texto de mensagem, e **sem query string**. Pelo `request_id` (header `X-Request-ID` da resposta)
  acha-se a requisição e o traceback de um 500: `docker logs ... | grep <request_id>`.
- **Saúde**: `GET /health` (liveness, estático) e `GET /ready` (banco, Redis, `alembic_version`
  no head; 503 com booleanos, sem detalhe).
- **Métricas**: `GET /metrics` (Prometheus), Bearer `METRICS_TOKEN`, **só pela rede interna** (o
  Caddy responde 404). Aponte o Prometheus para `http://api:8000/metrics` na rede do compose
  (inclua `api` em `ALLOWED_HOSTS`).

### Alertas sugeridos (o Alertmanager não faz parte desta entrega)

| Alerta | Condição |
|---|---|
| Fila parada | `bot_fila_mais_antiga_segundos > 300` |
| Worker fora | `worker_ativo = false` em `/bot/status` por > 2 min |
| Taxa de 5xx | `sum(rate(http_requests_total{status=~"5.."}[5m])) / sum(rate(http_requests_total[5m])) > 0.02` |
| Reuso de refresh | `increase(refresh_reuso_total[10m]) > 0` |
| Teto do Gemini | `chamadas_gemini_hoje / teto_gemini_dia >= 0.8` (`/bot/status`) |
| Falha de envio | `rate(whatsapp_envios_total{resultado="falha"}[10m]) > 0` |
| Redis | `increase(redis_falhas_total[5m]) > 0` |
| `/ready` falhando | 503 por > 1 min |
| Disco | uso do volume do banco e do backup > 80 % |
