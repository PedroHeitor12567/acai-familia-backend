"""Passos do worker durável do bot. A tabela `whatsapp_mensagens` é a fila: o webhook só grava
`recebida`; o worker reivindica, processa com sessão própria e recupera as travadas.

Aqui não há I/O de rede direto: tudo chega por ports (UoW, mensageiro, Gemini, notificador).
"""

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta

from app.application.bot.ports import EventoAtendente, Notificador, RelatorioRecuperacao
from app.application.bot.use_cases.processar_mensagem import ProcessarMensagem
from app.application.shared.contexto import mensagem_id_var
from app.application.unit_of_work import UnitOfWork
from app.domain.bot.regras import mascarar_wa_id

_log = logging.getLogger("app.worker")

# Abre uma UoW (e a sessão por trás) e a fecha ao sair; o worker abre uma por mensagem.
UowFactory = Callable[[], AbstractAsyncContextManager[UnitOfWork]]
Relogio = Callable[[], datetime]


def _agora() -> datetime:
    return datetime.now(UTC)


class ReivindicarEProcessar:
    """Um passo do loop: reivindica a próxima mensagem e a processa. Devolve False sem trabalho."""

    def __init__(
        self,
        abrir_uow: UowFactory,
        criar_processador: Callable[[UnitOfWork], ProcessarMensagem],
        agora: Relogio = _agora,
    ) -> None:
        self._abrir_uow = abrir_uow
        self._criar_processador = criar_processador
        self._agora = agora

    async def executar(self) -> bool:
        async with self._abrir_uow() as uow:
            try:
                msg = await uow.bot.reivindicar_proxima(self._agora())
                await uow.commit()
            except Exception:
                await uow.rollback()
                raise
        if msg is None:
            return False
        # Sessão nova, nunca a da reivindicação: o processamento faz seus próprios commits.
        token = mensagem_id_var.set(msg.id)
        try:
            async with self._abrir_uow() as uow:
                await self._criar_processador(uow).executar(msg.message_id, reservada=msg)
        finally:
            mensagem_id_var.reset(token)
        return True


class RecuperarTravadas:
    """Devolve à fila a mensagem `processando` há mais de `timeout_s` (worker que morreu).
    Esgotadas as tentativas, vira `falhou` e o atendente é avisado."""

    def __init__(
        self,
        abrir_uow: UowFactory,
        notificador: Notificador,
        timeout_s: int,
        max_tentativas: int,
        agora: Relogio = _agora,
    ) -> None:
        self._abrir_uow = abrir_uow
        self._notificador = notificador
        self._timeout_s = timeout_s
        self._max = max_tentativas
        self._agora = agora

    async def executar(self) -> RelatorioRecuperacao:
        async with self._abrir_uow() as uow:
            try:
                rel = await uow.bot.recuperar_travadas(self._agora(), self._timeout_s, self._max)
                await uow.commit()
            except Exception:
                await uow.rollback()
                raise
        for m in rel.esgotadas:
            try:
                await self._notificador.publicar(
                    EventoAtendente(
                        "falha_processamento",
                        {"wa_id": mascarar_wa_id(m.wa_id), "motivo": "tentativas_esgotadas"},
                    )
                )
            except Exception as erro:  # o aviso nunca derruba a manutenção
                _log.warning("worker: falha ao avisar o atendente (%s)", type(erro).__name__)
        if rel.reenfileiradas or rel.esgotadas:
            _log.warning(
                "worker: mensagens travadas recuperadas",
                extra={"reenfileiradas": rel.reenfileiradas, "esgotadas": len(rel.esgotadas)},
            )
        return rel


async def aplicar_retencao(uow: UnitOfWork, agora: datetime, dias: int) -> int:
    """Retenção LGPD: anula o texto das mensagens mais antigas que `dias`. Sem commit."""
    return await uow.bot.anular_textos_antes(agora - timedelta(days=dias))


class ManutencaoPeriodica:
    """Retenção LGPD e limpeza de refresh tokens vencidos há mais de 1 dia."""

    def __init__(self, abrir_uow: UowFactory, retencao_dias: int, agora: Relogio = _agora) -> None:
        self._abrir_uow = abrir_uow
        self._dias = retencao_dias
        self._agora = agora

    async def executar(self) -> dict[str, int]:
        agora = self._agora()
        async with self._abrir_uow() as uow:
            try:
                textos = await aplicar_retencao(uow, agora, self._dias)
                tokens = await uow.refresh_tokens.remover_vencidos(agora - timedelta(days=1))
                dispositivos = await uow.dispositivos.remover_vencidos(agora - timedelta(days=30))
                await uow.commit()
            except Exception:
                await uow.rollback()
                raise
        return {
            "textos_anulados": textos,
            "refresh_removidos": tokens,
            "dispositivos_removidos": dispositivos,
        }
