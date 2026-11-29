"""Throttle de login em Redis (sorted set + Lua atômico), com fallback em memória local."""

import uuid

from redis.asyncio import Redis

from app.domain.exceptions import MuitasTentativas
from app.infrastructure.redis.cliente import hash_chave, tentar
from app.infrastructure.security.rate_limit import InMemoryLoginThrottle

# KEYS[1]=zset; ARGV: janela_ms, maximo. Devolve 0 (livre) ou os segundos até liberar.
_VERIFICAR = """
local t = redis.call('TIME')
local agora = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', agora - tonumber(ARGV[1]))
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then
  local mais_antiga = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local espera = tonumber(ARGV[1]) - (agora - tonumber(mais_antiga[2]))
  return math.floor(espera / 1000) + 1
end
return 0
"""

# KEYS[1]=zset; ARGV: janela_ms, membro único.
_FALHA = """
local t = redis.call('TIME')
local agora = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZADD', KEYS[1], agora, ARGV[2])
redis.call('PEXPIRE', KEYS[1], ARGV[1])
return 1
"""


class RedisLoginThrottle:
    """Mesmas regras do limitador em memória: `maximo` falhas em `janela_s`.

    Redis fora do ar: degrada para o limitador local (por réplica) e loga ERROR; o login segue.
    """

    def __init__(
        self,
        cliente: Redis,
        prefixo: str,
        nome: str,
        maximo: int,
        janela_s: int,
    ) -> None:
        self._r = cliente
        self._base = f"{prefixo}throttle:{nome}:"
        self._nome = f"throttle_{nome}"
        self._max = maximo
        self._janela_ms = janela_s * 1000
        self._local = InMemoryLoginThrottle(maximo, janela_s)
        self._verificar = cliente.register_script(_VERIFICAR)
        self._falha = cliente.register_script(_FALHA)

    def _k(self, chave: str) -> str:
        return self._base + hash_chave(chave)

    async def verificar(self, chave: str) -> None:
        async def no_redis() -> None:
            espera = int(
                await self._verificar(keys=[self._k(chave)], args=[self._janela_ms, self._max])
            )
            if espera > 0:
                raise MuitasTentativas(espera)

        await tentar(self._nome, no_redis, lambda: self._local.verificar(chave))

    async def registrar_falha(self, chave: str) -> None:
        async def no_redis() -> None:
            await self._falha(keys=[self._k(chave)], args=[self._janela_ms, uuid.uuid4().hex])

        await tentar(self._nome, no_redis, lambda: self._local.registrar_falha(chave))

    async def zerar(self, chave: str) -> None:
        async def no_redis() -> None:
            await self._r.delete(self._k(chave))

        await tentar(self._nome, no_redis, lambda: self._local.zerar(chave))

    def zerar_tudo(self) -> None:
        """Só o estado local (testes); as chaves do Redis expiram sozinhas."""
        self._local.zerar_tudo()
