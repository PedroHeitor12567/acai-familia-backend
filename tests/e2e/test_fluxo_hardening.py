"""Fluxo ponta a ponta da Fase 6 (SQLite, fakes de WhatsApp e Gemini, nenhuma rede):

login -> refresh em rotação -> reuso detectado -> relogin -> alterar senha invalida o refresh
antigo -> webhook só grava -> worker processa e cria a comanda -> aviso ao atendente -> worker
morto no meio de uma mensagem -> recuperação sem duplicar a comanda -> /ready e /metrics.

Redis e PostgreSQL reais são cobertos em `test_redis.py` e `test_postgres_*.py` (marcadores
`redis` e `postgres`, que rodam no CI com os serviços).
"""

from datetime import timedelta

from sqlalchemy import func, select, text

from app.application.bot.use_cases.worker import RecuperarTravadas
from app.bootstrap.container import build_uow_factory
from app.bootstrap.saude import head_do_codigo
from app.domain.usuarios.entities import Papel
from app.infrastructure.persistence.bot.models import WhatsappMensagemModel
from app.infrastructure.persistence.comandas.models import ComandaModel
from tests.bot_helpers import Relogio, payload_texto, pedido, so_intencao
from tests.conftest import SENHA, BotCtx, CriarUsuarioFn

NOVA_SENHA = "outra-senha-forte-9"


async def test_fluxo_de_hardening(bot_ctx: BotCtx, criar_usuario: CriarUsuarioFn) -> None:
    c = bot_ctx.client
    sem = bot_ctx.sem
    await criar_usuario("admin@acai.com", Papel.ADMIN)

    # --- sessões: rotação, reuso, relogin, troca de senha -------------------------------------
    login = (await c.post("/auth/login", json={"email": "admin@acai.com", "senha": SENHA})).json()
    h1 = (await c.post("/auth/refresh", json={"refresh_token": login["refresh_token"]})).json()
    reuso = await c.post("/auth/refresh", json={"refresh_token": login["refresh_token"]})
    assert reuso.status_code == 401 and reuso.json()["code"] == "token_invalido"
    derrubado = await c.post("/auth/refresh", json={"refresh_token": h1["refresh_token"]})
    assert derrubado.status_code == 401  # o reuso derrubou a família inteira

    de_novo = (await c.post("/auth/login", json={"email": "admin@acai.com", "senha": SENHA})).json()
    headers = {"Authorization": f"Bearer {de_novo['access_token']}"}
    troca = await c.post(
        "/auth/alterar-senha",
        json={"senha_atual": SENHA, "nova_senha": NOVA_SENHA},
        headers=headers,
    )
    assert troca.status_code == 200
    antigo = await c.post("/auth/refresh", json={"refresh_token": de_novo["refresh_token"]})
    assert antigo.status_code == 401
    atual = await c.post("/auth/refresh", json={"refresh_token": troca.json()["refresh_token"]})
    assert atual.status_code == 200  # a sessão atual seguiu com o par novo
    headers = {"Authorization": f"Bearer {atual.json()['access_token']}"}

    # --- webhook só grava; o worker processa e cria a comanda --------------------------------
    bot_ctx.interpretador.fila = [pedido(sem.produto_id, sem.tamanho_id), so_intencao("confirmar")]
    await bot_ctx.post(payload_texto("quero um açaí", message_id="wamid.1"), processar=False)
    await bot_ctx.post(payload_texto("sim", message_id="wamid.2"), processar=False)
    status = (await c.get("/bot/status", headers=headers)).json()
    assert status["fila_pendente"] == 2 and status["worker_ativo"] is None
    assert bot_ctx.mensageiro.enviadas == []  # nada foi processado ainda

    assert await bot_ctx.processar() == 2
    assert await _contar(bot_ctx, ComandaModel) == 1
    assert bot_ctx.notificador.tipos == ["pedido_whatsapp"]  # o atendente foi avisado
    assert (await c.get("/bot/status", headers=headers)).json()["fila_pendente"] == 0

    # --- worker morto depois de criar a comanda: a recuperação não duplica -------------------
    relogio = Relogio()
    async with bot_ctx.factory() as s:
        sim = await s.scalar(
            select(WhatsappMensagemModel).where(WhatsappMensagemModel.message_id == "wamid.2")
        )
        assert sim is not None and sim.comanda_id is not None
        sim.status, sim.reservada_em, sim.resposta_status = "processando", relogio(), "nao_enviada"
        await s.commit()
    recuperar = RecuperarTravadas(
        build_uow_factory(bot_ctx.factory),
        bot_ctx.notificador,
        timeout_s=120,
        max_tentativas=3,
        agora=lambda: relogio() + timedelta(seconds=121),
    )
    await recuperar.executar()
    assert await bot_ctx.processar() == 0  # não volta para a fila
    assert await _contar(bot_ctx, ComandaModel) == 1

    # --- /ready e /metrics coerentes ---------------------------------------------------------
    async with bot_ctx.factory() as s:
        await s.execute(
            text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32))")
        )
        await s.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": head_do_codigo()})
        await s.commit()
    pronto = await c.get("/ready")
    assert pronto.status_code == 200 and pronto.json() == {
        "db": True,
        "redis": True,
        "migrations": True,
    }
    metricas = (await c.get("/metrics")).text
    assert 'bot_mensagens_total{status="processada"}' in metricas
    assert "refresh_reuso_total" in metricas and "bot_fila_pendente 0.0" in metricas


async def _contar(ctx: BotCtx, modelo: type) -> int:
    async with ctx.factory() as s:
        return int(await s.scalar(select(func.count()).select_from(modelo)) or 0)
