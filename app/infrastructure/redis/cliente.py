"""Cliente Redis assíncrono único por processo e política comum de falha."""

import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.application.shared import telemetria

log = logging.getLogger("app.redis")

_T = TypeVar("_T")

# Erros que significam "Redis indisponível" (rede, timeout, protocolo).
ERROS_REDIS = (RedisError, OSError, TimeoutError)


def criar_cliente(url: str) -> Redis:
    """Timeouts curtos: Redis lento não pode segurar a requisição de login nem o webhook."""
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_timeout=1,
        socket_connect_timeout=1,
        health_check_interval=30,
    )


def hash_chave(valor: str) -> str:
    """Chaves nunca levam e-mail, IP ou número em claro."""
    return hashlib.sha256(valor.encode()).hexdigest()


def registrar_falha_redis(componente: str, erro: BaseException) -> None:
    # Só o tipo do erro: a mensagem pode trazer host e credenciais da URL.
    log.error("redis indisponível", extra={"componente": componente, "erro": type(erro).__name__})
    telemetria.contar("redis_falha", componente=componente)


async def tentar(
    componente: str,
    operacao: Callable[[], Awaitable[_T]],
    alternativa: Callable[[], Awaitable[_T]],
) -> _T:
    """Roda no Redis; se ele estiver fora do ar, loga ERROR e usa a alternativa da política."""
    try:
        return await operacao()
    except ERROS_REDIS as erro:
        registrar_falha_redis(componente, erro)
        return await alternativa()
