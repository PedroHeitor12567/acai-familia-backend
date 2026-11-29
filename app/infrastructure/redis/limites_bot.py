"""Limitador por número e teto diário do Gemini em Redis."""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Literal

from redis.asyncio import Redis

from app.infrastructure.bot_limites import ContadorGeminiDiario, LimitadorJanelaDeslizante
from app.infrastructure.redis.cliente import hash_chave, tentar

_TTL_DIA_S = 48 * 3600  # sobra para o fuso/virada; a chave do dia seguinte já é outra

# KEYS[1]=zset, KEYS[2]=marca de aviso; ARGV: janela_ms, maximo, membro único.
# Devolve 'ok', 'aviso' (só uma vez por estouro) ou 'silencio'.
_REGISTRAR = """
local t = redis.call('TIME')
local agora = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', agora - tonumber(ARGV[1]))
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[2]) then
  redis.call('ZADD', KEYS[1], agora, ARGV[3])
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
  redis.call('DEL', KEYS[2])
  return 'ok'
end
if redis.call('SET', KEYS[2], '1', 'NX', 'PX', ARGV[1]) then
  return 'aviso'
end
return 'silencio'
"""


class RedisLimitadorMensagens:
    """N mensagens por janela, por número. Redis fora do ar: limitador local (por réplica)."""

    def __init__(self, cliente: Redis, prefixo: str, maximo: int, janela_s: int) -> None:
        self._base = f"{prefixo}bot:limite:"
        self._max = maximo
        self._janela_ms = janela_s * 1000
        self._local = LimitadorJanelaDeslizante(maximo, janela_s)
        self._script = cliente.register_script(_REGISTRAR)

    async def registrar(self, chave: str) -> Literal["ok", "aviso", "silencio"]:
        h = hash_chave(chave)  # o número do cliente nunca vai em claro para o Redis

        async def no_redis() -> Literal["ok", "aviso", "silencio"]:
            r = await self._script(
                keys=[f"{self._base}{h}", f"{self._base}{h}:aviso"],
                args=[self._janela_ms, self._max, uuid.uuid4().hex],
            )
            return r if r in ("ok", "aviso", "silencio") else "ok"

        return await tentar("limitador_bot", no_redis, lambda: self._local.registrar(chave))

    def zerar_tudo(self) -> None:
        self._local.zerar_tudo()


def _hoje_utc() -> date:
    return datetime.now(UTC).date()


class RedisContadorGemini:
    """Teto diário de chamadas ao Gemini (`INCR gemini:AAAA-MM-DD`, dia em UTC).

    **Fail-closed**: com o Redis fora do ar o teto é considerado estourado (o bot passa o cliente
    ao atendente). É preferível a gastar sem limite.
    """

    def __init__(
        self,
        cliente: Redis,
        prefixo: str,
        teto: int,
        hoje: Callable[[], date] = _hoje_utc,
    ) -> None:
        self._r = cliente
        self._base = f"{prefixo}gemini:"
        self._teto = teto
        self._hoje = hoje
        self._avisou_local: date | None = None

    def _chave(self) -> str:
        return f"{self._base}{self._hoje().isoformat()}"

    async def consumir(self) -> bool:
        async def no_redis() -> bool:
            chave = self._chave()
            async with self._r.pipeline(transaction=True) as p:
                p.incr(chave)
                p.expire(chave, _TTL_DIA_S, nx=True)
                usados, _ = await p.execute()
            return int(usados) <= self._teto

        async def fechado() -> bool:
            return False

        return await tentar("contador_gemini", no_redis, fechado)

    async def usados_hoje(self) -> int:
        async def no_redis() -> int:
            valor = await self._r.get(self._chave())
            return min(int(valor or 0), self._teto)

        async def fechado() -> int:
            return self._teto

        return await tentar("contador_gemini", no_redis, fechado)

    def teto(self) -> int:
        return self._teto

    async def marcar_aviso_teto(self) -> bool:
        async def no_redis() -> bool:
            return bool(await self._r.set(f"{self._chave()}:aviso", "1", nx=True, ex=_TTL_DIA_S))

        async def local() -> bool:
            hoje = self._hoje()
            if self._avisou_local == hoje:
                return False
            self._avisou_local = hoje
            return True

        return await tentar("contador_gemini", no_redis, local)

    def zerar(self) -> None:
        """Só o estado local (testes)."""
        self._avisou_local = None


__all__ = ["ContadorGeminiDiario", "RedisContadorGemini", "RedisLimitadorMensagens"]
