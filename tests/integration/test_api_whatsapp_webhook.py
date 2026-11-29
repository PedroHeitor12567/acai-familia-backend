"""Webhook do WhatsApp pela API completa (SQLite, fakes de WhatsApp/Gemini, sem rede)."""

import logging
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import func, select

from app.application.bot.ports import FiltrosMensagem
from app.bootstrap.container import build_uow
from app.config import get_settings
from app.domain.bot import textos
from app.domain.bot.entidades import StatusMensagem
from app.domain.bot.erros import InterpretadorIndisponivel
from app.infrastructure.persistence.bot.models import WhatsappMensagemModel
from tests.bot_helpers import (
    VERIFY_TOKEN,
    WA_ID,
    assinar,
    corpo_json,
    payload_texto,
    pedido,
    so_intencao,
)
from tests.conftest import BotCtx


async def _registros(ctx: BotCtx) -> int:
    async with ctx.factory() as s:
        return int(await s.scalar(select(func.count()).select_from(WhatsappMensagemModel)) or 0)


async def _mensagens(ctx: BotCtx) -> list:  # type: ignore[type-arg]
    async with ctx.factory() as s:
        itens, _ = await build_uow(s).bot.listar_mensagens(FiltrosMensagem(), 100, 0)
    return itens


# --- GET: handshake -----------------------------------------------------------------------


async def test_handshake_com_token_certo_devolve_o_challenge_em_texto_puro(bot_ctx: BotCtx) -> None:
    r = await bot_ctx.client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "12345",
        },
    )
    assert r.status_code == 200 and r.text == "12345"
    assert r.headers["content-type"].startswith("text/plain")


@pytest.mark.parametrize(
    "params",
    [
        {"hub.mode": "subscribe", "hub.verify_token": "errado", "hub.challenge": "1"},
        {"hub.mode": "unsubscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "1"},
        {"hub.mode": "subscribe", "hub.challenge": "1"},
        {"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN},
        {},
    ],
)
async def test_handshake_invalido_e_403(bot_ctx: BotCtx, params: dict[str, str]) -> None:
    r = await bot_ctx.client.get("/webhooks/whatsapp", params=params)
    assert r.status_code == 403


# --- POST: assinatura ----------------------------------------------------------------------


@pytest.mark.parametrize("assinatura", [False, "sha256=" + "0" * 64, "sha1=abc", "lixo"])
async def test_assinatura_invalida_ou_ausente_e_403_e_nada_e_gravado(
    bot_ctx: BotCtx, assinatura: str | bool, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    r = await bot_ctx.post(payload_texto("texto-secreto-do-cliente"), assinatura=assinatura)
    assert r.status_code == 403 and r.json()["code"] == "assinatura_invalida"
    assert await _registros(bot_ctx) == 0
    assert bot_ctx.mensageiro.enviadas == [] and bot_ctx.interpretador.textos_recebidos == []
    assert "texto-secreto-do-cliente" not in caplog.text  # o corpo não vai para o log


async def test_assinatura_de_outro_corpo_e_403(bot_ctx: BotCtx) -> None:
    valida_de_outro = assinar(corpo_json(payload_texto("outro")))
    r = await bot_ctx.post(payload_texto("quero"), assinatura=valida_de_outro)
    assert r.status_code == 403 and await _registros(bot_ctx) == 0


# --- POST: recebimento ---------------------------------------------------------------------


async def test_mensagem_valida_responde_200_e_e_processada(bot_ctx: BotCtx) -> None:
    r = await bot_ctx.post(payload_texto("oi"))
    assert r.status_code == 200
    [msg] = await _mensagens(bot_ctx)
    assert msg.status is StatusMensagem.PROCESSADA and msg.wa_id == WA_ID
    assert bot_ctx.mensageiro.textos == [textos.SAUDACAO_PADRAO]


async def test_mensagem_duplicada_responde_200_e_so_um_registro(bot_ctx: BotCtx) -> None:
    for _ in range(3):
        r = await bot_ctx.post(payload_texto("oi", message_id="wamid.dup"))
        assert r.status_code == 200
    assert await _registros(bot_ctx) == 1
    assert (
        len(bot_ctx.mensageiro.enviadas) == 1 and len(bot_ctx.interpretador.textos_recebidos) == 1
    )


async def test_statuses_sao_aceitos_sem_processar(bot_ctx: BotCtx) -> None:
    payload = {
        "entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.x", "status": "read"}]}}]}]
    }
    r = await bot_ctx.post(payload)
    assert r.status_code == 200 and await _registros(bot_ctx) == 0
    assert bot_ctx.mensageiro.enviadas == []


async def test_json_invalido_com_assinatura_boa_e_200_sem_efeito(bot_ctx: BotCtx) -> None:
    corpo = b"isto nao e json"
    r = await bot_ctx.client.post(
        "/webhooks/whatsapp", content=corpo, headers={"X-Hub-Signature-256": assinar(corpo)}
    )
    assert r.status_code == 200 and await _registros(bot_ctx) == 0


async def test_corpo_grande_demais_e_413(bot_ctx: BotCtx) -> None:
    grande = b"x" * 1_100_000
    r = await bot_ctx.client.post(
        "/webhooks/whatsapp", content=grande, headers={"X-Hub-Signature-256": assinar(grande)}
    )
    assert r.status_code == 413 and await _registros(bot_ctx) == 0


async def test_corpo_grande_sem_content_length_tambem_e_413(bot_ctx: BotCtx) -> None:
    async def pedacos() -> AsyncIterator[bytes]:
        for _ in range(12):
            yield b"x" * 100_000  # transferência em pedaços: não há Content-Length

    r = await bot_ctx.client.post("/webhooks/whatsapp", content=pedacos())
    assert r.status_code == 413 and await _registros(bot_ctx) == 0


async def test_webhook_responde_200_mesmo_com_o_gemini_fora(bot_ctx: BotCtx) -> None:
    bot_ctx.interpretador.fila = [InterpretadorIndisponivel("timeout")]
    r = await bot_ctx.post(payload_texto("quero um açaí"))
    assert r.status_code == 200
    [msg] = await _mensagens(bot_ctx)
    assert msg.status is StatusMensagem.FALHOU
    assert bot_ctx.mensageiro.textos == [textos.INSTABILIDADE]
    assert bot_ctx.notificador.tipos == ["falha_gemini"]


async def test_varias_mensagens_no_mesmo_post_sao_independentes(bot_ctx: BotCtx) -> None:
    payload = payload_texto("a", message_id="wamid.1")
    payload["entry"][0]["changes"][0]["value"]["messages"].append(
        {"id": "wamid.2", "from": WA_ID, "type": "text", "text": {"body": "b"}}
    )
    r = await bot_ctx.post(payload)
    assert r.status_code == 200 and await _registros(bot_ctx) == 2


async def test_bot_desligado_grava_mas_nao_processa_nem_responde(bot_ctx: BotCtx) -> None:
    ligado = bot_ctx.app.dependency_overrides[get_settings]()
    bot_ctx.app.dependency_overrides[get_settings] = lambda: ligado.model_copy(
        update={"bot_ativo": False}
    )
    r = await bot_ctx.post(payload_texto("oi"))
    assert r.status_code == 200
    [msg] = await _mensagens(bot_ctx)
    assert msg.status is StatusMensagem.IGNORADA
    assert bot_ctx.mensageiro.enviadas == [] and bot_ctx.interpretador.textos_recebidos == []


async def test_webhook_nao_exige_jwt_e_o_texto_nao_vai_para_o_log(
    bot_ctx: BotCtx, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    sem = bot_ctx.sem
    bot_ctx.interpretador.fila = [pedido(sem.produto_id, sem.tamanho_id)]
    r = await bot_ctx.post(payload_texto("meu pedido secretíssimo"))
    assert r.status_code == 200  # sem Authorization
    assert "secretíssimo" not in caplog.text and WA_ID not in caplog.text
    bot_ctx.interpretador.fila = [so_intencao("confirmar")]


def test_segredos_do_bot_nao_tem_valor_padrao() -> None:
    campos = type(get_settings()).model_fields
    for nome in (
        "whatsapp_verify_token",
        "whatsapp_app_secret",
        "whatsapp_access_token",
        "gemini_api_key",
    ):
        assert campos[nome].default is None
    assert campos["bot_ativo"].default is False


async def test_webhook_so_grava_recebida_e_nao_processa(bot_ctx: BotCtx) -> None:
    r = await bot_ctx.post(payload_texto("oi", message_id="wamid.fila"), processar=False)
    assert r.status_code == 200
    async with bot_ctx.factory() as s:
        [m] = list(await s.scalars(select(WhatsappMensagemModel)))
    assert m.status == "recebida" and m.tentativas == 0 and m.reservada_em is None
    assert bot_ctx.mensageiro.enviadas == [] and bot_ctx.interpretador.textos_recebidos == []
    assert await bot_ctx.processar() == 1  # só o worker processa
    assert len(bot_ctx.mensageiro.enviadas) == 1


async def test_webhook_nao_usa_background_tasks() -> None:
    import inspect

    from app.interfaces.http.routers import whatsapp_webhook

    assert "BackgroundTasks" not in inspect.getsource(whatsapp_webhook)
