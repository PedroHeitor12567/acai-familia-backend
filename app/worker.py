"""Worker do bot: `python -m app.worker`. Consome a fila (`whatsapp_mensagens`), recupera as
travadas e roda a manutenção periódica. Desliga limpo no SIGTERM/SIGINT."""

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.application.bot.ports import LockManutencao, MonitorWorker
from app.application.bot.use_cases.worker import (
    ManutencaoPeriodica,
    RecuperarTravadas,
    ReivindicarEProcessar,
)
from app.config import Settings

log = logging.getLogger("app.worker")

_PULSO_S = 10  # intervalo entre heartbeats (o TTL do Redis é 30 s)


def _agora() -> datetime:
    return datetime.now(UTC)


class Worker:
    def __init__(
        self,
        passo: ReivindicarEProcessar,
        recuperar: RecuperarTravadas,
        manutencao: ManutencaoPeriodica,
        monitor: MonitorWorker,
        lock: LockManutencao,
        *,
        poll_s: float = 1.0,
        recuperar_a_cada_s: int = 30,
        manutencao_a_cada_s: int = 3600,
        agora: Callable[[], datetime] = _agora,
    ) -> None:
        self._passo = passo
        self._recuperar = recuperar
        self._manutencao = manutencao
        self._monitor = monitor
        self._lock = lock
        self._poll_s = poll_s
        self._recuperar_s = recuperar_a_cada_s
        self._manutencao_s = manutencao_a_cada_s
        self._agora = agora
        self._ultimo: dict[str, datetime] = {}
        self.parada = asyncio.Event()

    def parar(self) -> None:
        """Para de reivindicar; a mensagem em curso termina antes de o loop sair."""
        self.parada.set()

    def _devido(self, nome: str, intervalo_s: int) -> bool:
        agora = self._agora()
        ultimo = self._ultimo.get(nome)
        if ultimo is not None and agora - ultimo < timedelta(seconds=intervalo_s):
            return False
        self._ultimo[nome] = agora
        return True

    async def ciclo(self) -> bool:
        """Um passo do loop (heartbeat, recuperação, manutenção, uma mensagem). True se houve
        mensagem processada."""
        if self._devido("pulso", _PULSO_S):
            await self._monitor.pulsar()
        if self._devido("recuperar", self._recuperar_s):
            await self._seguro("recuperar", self._recuperar.executar)
        if self._devido("manutencao", self._manutencao_s) and await self._lock.adquirir(
            self._manutencao_s
        ):
            await self._seguro("manutencao", self._manutencao.executar)
        return bool(await self._seguro("passo", self._passo.executar))

    @staticmethod
    async def _seguro(nome: str, fn: Callable[[], object]) -> object:
        """Um erro num passo não derruba o worker: loga (só o tipo) e segue."""
        try:
            resultado = fn()
            if asyncio.iscoroutine(resultado):
                return await resultado
            return resultado
        except Exception as erro:
            log.error("worker: erro em %s (%s)", nome, type(erro).__name__)
            return None

    async def rodar(self) -> None:
        log.info("worker iniciado")
        while not self.parada.is_set():
            trabalhou = await self.ciclo()
            if not trabalhou:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.parada.wait(), timeout=self._poll_s)
        log.info("worker encerrado")


def criar_worker(settings: Settings) -> Worker:
    # Importa aqui: o módulo é testável sem montar o container inteiro.
    from app.bootstrap.container import build_worker

    return build_worker(settings)


async def main() -> None:
    os.environ["DB_APPLICATION_NAME"] = "acai-worker"  # antes de qualquer get_settings()
    from app.config import get_settings
    from app.infrastructure.observabilidade.logging import configurar_logging
    from app.infrastructure.observabilidade.metricas import ligar_telemetria

    settings = get_settings()
    configurar_logging(settings.log_level, settings.log_format)
    ligar_telemetria()
    worker = criar_worker(settings)
    loop = asyncio.get_running_loop()
    for sinal in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):  # Windows não tem add_signal_handler
            loop.add_signal_handler(sinal, worker.parar)
    tarefa = asyncio.create_task(worker.rodar())
    espera_parada = asyncio.create_task(worker.parada.wait())
    await asyncio.wait({tarefa, espera_parada}, return_when=asyncio.FIRST_COMPLETED)
    espera_parada.cancel()
    if not tarefa.done():
        try:
            await asyncio.wait_for(tarefa, timeout=settings.bot_worker_shutdown_s)
        except TimeoutError:
            # A mensagem fica `processando` e a recuperação a devolve à fila.
            log.error("worker: encerramento forçado depois de %ss", settings.bot_worker_shutdown_s)


if __name__ == "__main__":
    asyncio.run(main())
