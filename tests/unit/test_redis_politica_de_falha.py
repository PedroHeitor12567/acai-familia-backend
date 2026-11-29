"""Política de falha do Redis (seção 4.2): roda sem Redis, apontando para uma porta fechada."""

import logging
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from app.application.bot.ports import EventoAtendente
from app.config import Settings
from app.domain.exceptions import MuitasTentativas
from app.infrastructure.redis.cliente import criar_cliente
from app.infrastructure.redis.eventos import RedisBroadcaster
from app.infrastructure.redis.limites_bot import RedisContadorGemini, RedisLimitadorMensagens
from app.infrastructure.redis.throttle import RedisLoginThrottle

PREFIXO = "acai:teste:"


@pytest.fixture
async def morto() -> AsyncIterator[Redis]:
    cliente = criar_cliente("redis://127.0.0.1:1/0")  # porta fechada
    yield cliente
    await cliente.aclose()


async def test_throttle_degrada_para_memoria_local_e_loga_erro(
    morto: Redis, caplog: pytest.LogCaptureFixture
) -> None:
    t = RedisLoginThrottle(morto, PREFIXO, "login", 2, 300)
    with caplog.at_level(logging.ERROR, logger="app.redis"):
        for _ in range(2):
            await t.verificar("ip:a@a.com")
            await t.registrar_falha("ip:a@a.com")
        with pytest.raises(MuitasTentativas):  # o bloqueio local continua valendo
            await t.verificar("ip:a@a.com")
        await t.verificar("ip:b@b.com")  # outra chave não é afetada
        await t.zerar("ip:a@a.com")
        await t.verificar("ip:a@a.com")
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    assert "127.0.0.1" not in caplog.text and "a@a.com" not in caplog.text


async def test_limitador_do_bot_degrada_para_memoria_local(morto: Redis) -> None:
    lim = RedisLimitadorMensagens(morto, PREFIXO, 2, 600)
    assert [await lim.registrar("5511") for _ in range(4)] == ["ok", "ok", "aviso", "silencio"]


async def test_teto_do_gemini_e_fail_closed(morto: Redis) -> None:
    c = RedisContadorGemini(morto, PREFIXO, 50)
    assert await c.consumir() is False  # sem Redis, o teto é considerado estourado
    assert await c.usados_hoje() == 50
    assert await c.marcar_aviso_teto() is True  # o aviso cai para a memória local, uma vez só
    assert await c.marcar_aviso_teto() is False


async def test_sse_sem_redis_entrega_so_na_replica_local(morto: Redis) -> None:
    b = RedisBroadcaster(morto, PREFIXO)
    fila = b.inscrever()
    await b.publicar(EventoAtendente("humano", {"motivo": "x"}))  # não levanta
    assert fila.get_nowait().tipo == "humano"


def test_redis_url_e_obrigatoria_em_producao() -> None:
    comum = {
        "_env_file": None,
        "database_url": "postgresql://u:p@db/acai",
        "secret_key": "x" * 40,
        "environment": "production",
        "allowed_hosts": ["api.acai.com.br"],
        "metrics_token": "token-de-metricas",
    }
    with pytest.raises(ValueError, match="REDIS_URL"):
        Settings(**comum)  # type: ignore[arg-type]
    ok = Settings(**comum, redis_url="redis://:senha@redis:6379/0")  # type: ignore[arg-type]
    assert ok.redis_chave_base == "acai:production:"
