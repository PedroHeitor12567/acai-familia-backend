"""Heartbeat do worker e lock da manutenção em Redis."""

from redis.asyncio import Redis

from app.infrastructure.redis.cliente import tentar

HEARTBEAT_TTL_S = 30


class RedisMonitorWorker:
    def __init__(self, cliente: Redis, prefixo: str) -> None:
        self._r = cliente
        self._chave = f"{prefixo}worker:heartbeat"

    async def pulsar(self) -> None:
        async def no_redis() -> None:
            await self._r.set(self._chave, "1", ex=HEARTBEAT_TTL_S)

        async def ignorar() -> None:
            return None

        await tentar("worker", no_redis, ignorar)

    async def ativo(self) -> bool | None:
        async def no_redis() -> bool | None:
            return bool(await self._r.exists(self._chave))

        async def desconhecido() -> bool | None:
            return None

        return await tentar("worker", no_redis, desconhecido)


class SemMonitorWorker:
    """Sem Redis não há como saber se o worker está vivo."""

    async def pulsar(self) -> None:
        return None

    async def ativo(self) -> bool | None:
        return None


class RedisLockManutencao:
    """`SET NX EX`: só um worker roda a manutenção por intervalo."""

    def __init__(self, cliente: Redis, prefixo: str) -> None:
        self._r = cliente
        self._chave = f"{prefixo}worker:manutencao"

    async def adquirir(self, ttl_s: int) -> bool:
        async def no_redis() -> bool:
            return bool(await self._r.set(self._chave, "1", nx=True, ex=ttl_s))

        async def sem_redis() -> bool:
            return False  # sem Redis não dá para garantir exclusão: pula este ciclo

        return await tentar("worker", no_redis, sem_redis)


class SemLockManutencao:
    async def adquirir(self, ttl_s: int) -> bool:
        return True
