"""Componentes em Redis real (Lua, INCR e Pub/Sub). Só rodam com `TEST_REDIS_URL`.

Cada teste usa um prefixo único, então não precisa limpar o Redis.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
from redis.asyncio import Redis

from app.application.bot.ports import EventoAtendente
from app.domain.exceptions import MuitasTentativas
from app.infrastructure.redis.cliente import criar_cliente
from app.infrastructure.redis.eventos import RedisBroadcaster
from app.infrastructure.redis.limites_bot import RedisContadorGemini, RedisLimitadorMensagens
from app.infrastructure.redis.throttle import RedisLoginThrottle

pytestmark = pytest.mark.redis


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    import os

    url = os.environ.get("TEST_REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL não definida")
    cliente = criar_cliente(url)
    yield cliente
    await cliente.aclose()


@pytest.fixture
def prefixo() -> str:
    return f"acai:teste:{uuid.uuid4().hex}:"


async def test_teto_do_gemini_com_100_tarefas_concorrentes(redis: Redis, prefixo: str) -> None:
    c = RedisContadorGemini(redis, prefixo, 50)
    resultados = await asyncio.gather(*(c.consumir() for _ in range(100)))
    assert sum(resultados) == 50
    assert await c.usados_hoje() == 50


async def test_aviso_do_teto_uma_vez_so_e_chave_expira_e_vira_com_o_dia(
    redis: Redis, prefixo: str
) -> None:
    dia = {"v": date(2026, 11, 29)}
    c = RedisContadorGemini(redis, prefixo, 1, hoje=lambda: dia["v"])
    avisos = await asyncio.gather(*(c.marcar_aviso_teto() for _ in range(20)))
    assert sum(avisos) == 1
    assert await c.consumir() is True and await c.consumir() is False
    ttl = await redis.ttl(f"{prefixo}gemini:2026-11-29")
    assert 0 < ttl <= 48 * 3600
    dia["v"] = date(2026, 11, 30)  # outro dia, outra chave: o contador recomeça
    assert await c.consumir() is True
    assert await c.marcar_aviso_teto() is True


async def test_limitador_do_bot_entre_duas_replicas(redis: Redis, prefixo: str) -> None:
    a = RedisLimitadorMensagens(redis, prefixo, 3, 600)
    b = RedisLimitadorMensagens(redis, prefixo, 3, 600)
    alternado = [await (a if i % 2 else b).registrar("5511987651234") for i in range(5)]
    assert alternado == ["ok", "ok", "ok", "aviso", "silencio"]
    assert await a.registrar("5511900000000") == "ok"  # outro número não é afetado


async def test_limitador_do_bot_emite_um_unico_aviso_com_chamadas_simultaneas(
    redis: Redis, prefixo: str
) -> None:
    replicas = [RedisLimitadorMensagens(redis, prefixo, 3, 600) for _ in range(2)]
    r = await asyncio.gather(*(replicas[i % 2].registrar("5511") for i in range(20)))
    assert r.count("ok") == 3 and r.count("aviso") == 1 and r.count("silencio") == 16


async def test_limitador_do_bot_volta_ao_ok_depois_da_janela(redis: Redis, prefixo: str) -> None:
    lim = RedisLimitadorMensagens(redis, prefixo, 1, 1)
    assert [await lim.registrar("x"), await lim.registrar("x")] == ["ok", "aviso"]
    await asyncio.sleep(1.3)
    assert await lim.registrar("x") == "ok"


async def test_throttle_de_login_compartilhado_e_sem_email_na_chave(
    redis: Redis, prefixo: str
) -> None:
    a = RedisLoginThrottle(redis, prefixo, "login", 3, 300)
    b = RedisLoginThrottle(redis, prefixo, "login", 3, 300)
    chave = "10.0.0.1:pessoa@acai.com"
    for _ in range(3):
        await a.verificar(chave)
        await a.registrar_falha(chave)
    with pytest.raises(MuitasTentativas) as erro:
        await b.verificar(chave)  # o bloqueio feito na réplica A vale na B
    assert 0 < erro.value.retry_after <= 300
    chaves = [k async for k in redis.scan_iter(f"{prefixo}*")]
    assert chaves and not any("pessoa" in k or "@" in k for k in chaves)
    await b.zerar(chave)
    await a.verificar(chave)


async def test_sse_entre_instancias_e_reconexao(redis: Redis, prefixo: str) -> None:
    a, b = RedisBroadcaster(redis, prefixo), RedisBroadcaster(redis, prefixo)
    await a.iniciar()
    await b.iniciar()
    try:
        fila = b.inscrever()
        await asyncio.sleep(0.3)  # tempo de a assinatura valer
        await a.publicar(EventoAtendente("pedido_whatsapp", {"comanda_id": 7}))
        evento = await asyncio.wait_for(fila.get(), timeout=3)
        assert evento.tipo == "pedido_whatsapp" and evento.dados == {"comanda_id": 7}

        # derruba as conexões de Pub/Sub (queda do Redis): as réplicas reconectam sozinhas
        await redis.client_kill_filter(_type="pubsub")
        await asyncio.sleep(2.5)
        await a.publicar(EventoAtendente("humano", {"motivo": "x"}))
        assert (await asyncio.wait_for(fila.get(), timeout=5)).tipo == "humano"
    finally:
        await a.parar()
        await b.parar()
