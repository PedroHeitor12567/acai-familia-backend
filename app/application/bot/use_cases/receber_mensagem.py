from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.application.unit_of_work import UnitOfWork
from app.domain.bot.entidades import MensagemEntrada, StatusMensagem


class ReceberMensagens:
    """Grava as mensagens do webhook com idempotência (`message_id` único) e devolve só as
    **novas** que devem ser processadas. Rápido: nenhuma chamada externa aqui."""

    def __init__(
        self,
        uow: UnitOfWork,
        extrair: Callable[[Any], list[MensagemEntrada]],
        bot_ativo: bool,
        agora: Callable[[], datetime] = lambda: datetime.now(UTC),
        permitidos: frozenset[str] = frozenset(),
    ) -> None:
        self._uow = uow
        self._extrair = extrair
        self._ativo = bot_ativo
        self._agora = agora
        self._permitidos = permitidos

    async def executar(self, payload: Any) -> list[MensagemEntrada]:
        novas: list[MensagemEntrada] = []
        try:
            for mensagem in self._extrair(payload):
                if self._permitidos and mensagem.wa_id not in self._permitidos:
                    continue  # fora da lista: nem é gravada (o número pode ser pessoal)
                agora = self._agora()
                if not await self._uow.bot.registrar_entrada(mensagem, agora):
                    continue  # reentrega da Meta: já recebida
                await self._uow.bot.atualizar_perfil(mensagem.wa_id, mensagem.nome_perfil, agora)
                if self._ativo:
                    novas.append(mensagem)
                else:
                    await self._uow.bot.finalizar(
                        mensagem.message_id, StatusMensagem.IGNORADA, agora
                    )
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return novas
