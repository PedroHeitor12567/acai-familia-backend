from collections.abc import Callable
from datetime import UTC, datetime

from app.application.bot.dto import StatusBot
from app.application.bot.ports import (
    BotRepository,
    ContadorGemini,
    FiltrosMensagem,
    MensagemRegistrada,
    MonitorWorker,
)
from app.application.shared.permissoes import exigir_gestor
from app.application.unit_of_work import UnitOfWork
from app.domain.usuarios.entities import Usuario


class ListarMensagens:
    def __init__(self, uow: UnitOfWork) -> None:
        self._bot: BotRepository = uow.bot

    async def executar(
        self, ator: Usuario, filtros: FiltrosMensagem, limit: int, offset: int
    ) -> tuple[list[MensagemRegistrada], int]:
        exigir_gestor(ator)
        return await self._bot.listar_mensagens(filtros, limit, offset)


class ObterStatusBot:
    def __init__(
        self,
        uow: UnitOfWork,
        contador: ContadorGemini,
        ativo: bool,
        monitor: MonitorWorker | None = None,
        agora: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._bot: BotRepository = uow.bot
        self._contador = contador
        self._ativo = ativo
        self._monitor = monitor
        self._agora = agora

    async def executar(self, ator: Usuario) -> StatusBot:
        exigir_gestor(ator)
        agora = self._agora()
        mensagens, falhas = await self._bot.contar_ultimas_24h(agora)
        fila = await self._bot.estatisticas_fila(agora)
        return StatusBot(
            ativo=self._ativo,
            mensagens_24h=mensagens,
            falhas_24h=falhas,
            chamadas_gemini_hoje=await self._contador.usados_hoje(),
            teto_gemini_dia=self._contador.teto(),
            fila_pendente=fila.pendentes,
            mais_antiga_s=fila.mais_antiga_s,
            worker_ativo=await self._monitor.ativo() if self._monitor else None,
        )
