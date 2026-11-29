"""Limites do bot em memória (1 réplica), no mesmo espírito do limitador de login.
Com várias réplicas, mover para Redis (Fase 6)."""

import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Literal


class LimitadorJanelaDeslizante:
    """N mensagens por janela, por chave (wa_id). Acima do limite: um único aviso e depois
    silêncio até a janela passar."""

    def __init__(
        self,
        maximo: int,
        janela_s: int,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = maximo
        self._janela = janela_s
        self._relogio = relogio
        self._marcas: dict[str, list[float]] = defaultdict(list)
        self._avisados: set[str] = set()

    def registrar(self, chave: str) -> Literal["ok", "aviso", "silencio"]:
        agora = self._relogio()
        recentes = [t for t in self._marcas[chave] if t > agora - self._janela]
        self._marcas[chave] = recentes
        if len(recentes) < self._max:
            recentes.append(agora)
            self._avisados.discard(chave)
            return "ok"
        if chave in self._avisados:
            return "silencio"
        self._avisados.add(chave)
        return "aviso"

    def zerar_tudo(self) -> None:
        self._marcas.clear()
        self._avisados.clear()


class ContadorGeminiDiario:
    """Teto diário de chamadas ao Gemini (custo). Zera na virada do dia (UTC)."""

    def __init__(
        self,
        teto: int,
        hoje: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ) -> None:
        self._teto = teto
        self._hoje = hoje
        self._dia = hoje()
        self._usados = 0
        self._avisou = False

    def _virar_dia(self) -> None:
        hoje = self._hoje()
        if hoje != self._dia:
            self._dia, self._usados, self._avisou = hoje, 0, False

    def consumir(self) -> bool:
        self._virar_dia()
        if self._usados >= self._teto:
            return False
        self._usados += 1
        return True

    def usados_hoje(self) -> int:
        self._virar_dia()
        return self._usados

    def teto(self) -> int:
        return self._teto

    def marcar_aviso_teto(self) -> bool:
        self._virar_dia()
        if self._avisou:
            return False
        self._avisou = True
        return True

    def zerar(self) -> None:
        self._usados = 0
        self._avisou = False
