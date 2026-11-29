"""API de gestão do bot (log de mensagens e status) e comandas geradas pelo bot."""

import pytest

from app.domain.usuarios.entities import Papel
from tests.bot_helpers import WA_ID, payload_texto, pedido, so_intencao
from tests.comandas_helpers import abrir_caixa_api, fechar_comanda_api
from tests.conftest import AuthHeaders, BotCtx


async def _enviar_algumas(ctx: BotCtx) -> None:
    await ctx.post(payload_texto("oi", message_id="wamid.1"))
    await ctx.post(payload_texto("oi de novo", message_id="wamid.2", wa_id="5521999998888"))


@pytest.mark.parametrize("papel", [Papel.ADMIN, Papel.GERENTE])
async def test_gestor_lista_mensagens_com_wa_id_mascarado(
    bot_ctx: BotCtx, auth_headers: AuthHeaders, papel: Papel
) -> None:
    headers = await auth_headers(f"{papel}@acai.com", papel)
    await _enviar_algumas(bot_ctx)
    r = await bot_ctx.client.get("/bot/mensagens", headers=headers)
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["total"] == 2 and corpo["limit"] == 20 and corpo["offset"] == 0
    assert {m["wa_id"] for m in corpo["itens"]} == {"+55 •• •••••-1234", "+55 •• •••••-8888"}
    texto_bruto = r.text
    assert WA_ID not in texto_bruto and "oi de novo" not in texto_bruto  # sem número nem texto
    assert "texto" not in corpo["itens"][0]


@pytest.mark.parametrize("papel", [Papel.CAIXA, Papel.ATENDENTE])
async def test_caixa_e_atendente_nao_veem_o_log_do_bot(
    bot_ctx: BotCtx, auth_headers: AuthHeaders, papel: Papel
) -> None:
    headers = await auth_headers(f"{papel}@acai.com", papel)
    for rota in ("/bot/mensagens", "/bot/status"):
        assert (await bot_ctx.client.get(rota, headers=headers)).status_code == 403


async def test_sem_token_e_401(bot_ctx: BotCtx) -> None:
    for rota in ("/bot/mensagens", "/bot/status", "/eventos/pedidos"):
        assert (await bot_ctx.client.get(rota)).status_code == 401


async def test_filtros_e_paginacao(bot_ctx: BotCtx, auth_headers: AuthHeaders) -> None:
    headers = await auth_headers("g@acai.com", Papel.GERENTE)
    await _enviar_algumas(bot_ctx)
    r = await bot_ctx.client.get("/bot/mensagens", params={"wa_id": WA_ID}, headers=headers)
    assert r.json()["total"] == 1
    r = await bot_ctx.client.get("/bot/mensagens", params={"status": "falhou"}, headers=headers)
    assert r.json()["total"] == 0
    r = await bot_ctx.client.get(
        "/bot/mensagens", params={"limit": 1, "offset": 1}, headers=headers
    )
    assert len(r.json()["itens"]) == 1 and r.json()["total"] == 2
    r = await bot_ctx.client.get("/bot/mensagens", params={"status": "invalido"}, headers=headers)
    assert r.status_code == 422


async def test_status_do_bot(bot_ctx: BotCtx, auth_headers: AuthHeaders) -> None:
    headers = await auth_headers("g@acai.com", Papel.GERENTE)
    await _enviar_algumas(bot_ctx)
    r = await bot_ctx.client.get("/bot/status", headers=headers)
    assert r.status_code == 200
    assert r.json() == {
        "ativo": True,
        "mensagens_24h": 2,
        "falhas_24h": 0,
        "chamadas_gemini_hoje": 2,
        "teto_gemini_dia": 2000,
        "fila_pendente": 0,
        "mais_antiga_s": None,
        "worker_ativo": None,  # sem Redis não há heartbeat
    }


async def test_status_mostra_a_fila_pendente(bot_ctx: BotCtx, auth_headers: AuthHeaders) -> None:
    headers = await auth_headers("g@acai.com", Papel.GERENTE)
    await bot_ctx.post(payload_texto("oi", message_id="wamid.1"), processar=False)
    await bot_ctx.post(
        payload_texto("oi", message_id="wamid.2", wa_id="5521999998888"), processar=False
    )
    corpo = (await bot_ctx.client.get("/bot/status", headers=headers)).json()
    assert corpo["fila_pendente"] == 2
    assert isinstance(corpo["mais_antiga_s"], int) and corpo["mais_antiga_s"] >= 0
    await bot_ctx.processar()
    corpo = (await bot_ctx.client.get("/bot/status", headers=headers)).json()
    assert corpo["fila_pendente"] == 0 and corpo["mais_antiga_s"] is None


async def test_comanda_do_bot_aparece_na_listagem_e_o_caixa_fecha_normalmente(
    bot_ctx: BotCtx, auth_headers: AuthHeaders
) -> None:
    gerente = await auth_headers("g@acai.com", Papel.GERENTE)
    caixa = await auth_headers("c@acai.com", Papel.CAIXA)
    sem = bot_ctx.sem
    bot_ctx.interpretador.fila = [
        pedido(sem.produto_id, sem.tamanho_id, adicional_id=sem.adicional_id),
        so_intencao("confirmar"),
    ]
    await bot_ctx.post(payload_texto("um açaí com granola", message_id="wamid.a", nome="João"))
    await bot_ctx.post(payload_texto("sim", message_id="wamid.b", nome="João"))

    r = await bot_ctx.client.get(
        "/comandas", params={"origem": "whatsapp", "status": "aberta"}, headers=caixa
    )
    [resumo] = r.json()["itens"]
    assert resumo["cliente_nome"] == "João" and resumo["origem"] == "whatsapp"
    assert resumo["aberta_por_id"] is None and resumo["total"] == "21.40"
    detalhe = await bot_ctx.client.get(f"/comandas/{resumo['id']}", headers=caixa)
    assert detalhe.json()["cliente_contato"] == WA_ID

    await abrir_caixa_api(bot_ctx.client, gerente)
    fechamento = await fechar_comanda_api(bot_ctx.client, caixa, resumo["id"])
    assert fechamento.status_code == 200, fechamento.text
