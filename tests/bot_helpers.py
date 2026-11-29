"""Fakes e utilitários dos testes do bot. Nenhum teste chama rede: WhatsApp e Gemini são fakes."""

import hashlib
import hmac
import itertools
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.bot.dto import ConfigBot
from app.application.bot.ports import EventoAtendente, FiltrosMensagem, MensagemRegistrada
from app.application.bot.use_cases.processar_mensagem import ProcessarMensagem
from app.application.bot.use_cases.receber_mensagem import ReceberMensagens
from app.application.comandas.ports import FiltrosComanda
from app.bootstrap.container import build_uow
from app.domain.bot.entidades import CardapioAtivo, MensagemEntrada
from app.domain.bot.erros import EnvioFalhou
from app.domain.comandas.entities import Comanda, OrigemComanda
from app.infrastructure.bot_limites import ContadorGeminiDiario, LimitadorJanelaDeslizante
from app.infrastructure.persistence.auditoria.models import AuditLogModel
from app.infrastructure.whatsapp.payload import extrair_mensagens

SEGREDO_APP = "segredo-do-app-de-teste"
VERIFY_TOKEN = "token-de-verificacao-de-teste"
WA_ID = "5511987651234"


class FakeMensageiro:
    def __init__(self, *, sempre_falha: bool = False) -> None:
        self.enviadas: list[tuple[str, str]] = []
        self.sempre_falha = sempre_falha
        self.tentativas = 0

    async def enviar_texto(self, wa_id: str, texto: str) -> None:
        self.tentativas += 1
        if self.sempre_falha:
            raise EnvioFalhou("falha_de_teste")
        self.enviadas.append((wa_id, texto))

    @property
    def textos(self) -> list[str]:
        return [t for _, t in self.enviadas]


class FakeInterpretador:
    """Devolve as respostas na ordem; a última se repete. Exceção na fila é levantada."""

    def __init__(self, *respostas: Any) -> None:
        self.fila = list(respostas)
        self.textos_recebidos: list[str] = []
        self.cardapios: list[CardapioAtivo] = []

    async def interpretar(self, texto: str, cardapio: CardapioAtivo) -> Any:
        self.textos_recebidos.append(texto)
        self.cardapios.append(cardapio)
        resposta = self.fila.pop(0) if len(self.fila) > 1 else self.fila[0]
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


class FakeNotificador:
    def __init__(self) -> None:
        self.eventos: list[EventoAtendente] = []

    async def publicar(self, evento: EventoAtendente) -> None:
        self.eventos.append(evento)

    @property
    def tipos(self) -> list[str]:
        return [e.tipo for e in self.eventos]


class Relogio:
    def __init__(self) -> None:
        self.agora = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.agora

    def avancar(self, **kwargs: float) -> None:
        self.agora += timedelta(**kwargs)


def pedido(
    produto_id: int, tamanho_id: int, *, adicional_id: int | None = None, **extra: Any
) -> dict[str, Any]:
    item: dict[str, Any] = {"produto_id": produto_id, "tamanho_id": tamanho_id, "quantidade": 1}
    if adicional_id is not None:
        item["adicionais"] = [{"adicional_id": adicional_id, "quantidade": 1}]
    item.update(extra)
    return {"intencao": "pedido", "itens": [item], "duvida": None}


def so_intencao(intencao: str, duvida: str | None = None) -> dict[str, Any]:
    return {"intencao": intencao, "itens": [], "duvida": duvida}


class Bot:
    """Monta um `ProcessarMensagem` por mensagem (sessão própria), como no processamento real."""

    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        interpretador: FakeInterpretador,
        *,
        mensageiro: FakeMensageiro | None = None,
        config: ConfigBot | None = None,
        limitador: LimitadorJanelaDeslizante | None = None,
        contador: ContadorGeminiDiario | None = None,
        relogio: Relogio | None = None,
        ativo: bool = True,
    ) -> None:
        self.factory = factory
        self.interpretador = interpretador
        self.mensageiro = mensageiro or FakeMensageiro()
        self.notificador = FakeNotificador()
        self.config = config or ConfigBot(ativo=ativo)
        self.limitador = limitador or LimitadorJanelaDeslizante(1000, 600)
        self.contador = contador or ContadorGeminiDiario(10_000)
        self.relogio = relogio or Relogio()
        self.ativo = ativo
        self._ids = itertools.count(1)

    async def enviar(
        self,
        texto: str | None = "oi",
        *,
        wa_id: str = WA_ID,
        tipo: str = "text",
        nome: str | None = "Maria da Silva",
        message_id: str | None = None,
    ) -> str:
        """Recebe (grava) e processa uma mensagem. Devolve o `message_id`."""
        mid = message_id or f"wamid.{next(self._ids)}"
        mensagem = MensagemEntrada(mid, wa_id, tipo, texto, nome)
        async with self.factory() as s:
            novas = await ReceberMensagens(
                build_uow(s), lambda _: [mensagem], self.ativo, self.relogio
            ).executar({})
        for nova in novas:
            await self.processar(nova.message_id)
        return mid

    async def processar(self, message_id: str) -> None:
        async with self.factory() as s:
            await ProcessarMensagem(
                build_uow(s),
                self.mensageiro,
                self.interpretador,
                self.notificador,
                self.limitador,
                self.contador,
                self.config,
                self.relogio,
            ).executar(message_id)

    async def mensagem(self, message_id: str) -> MensagemRegistrada:
        async with self.factory() as s:
            itens, _ = await build_uow(s).bot.listar_mensagens(FiltrosMensagem(), 100, 0)
        return next(x for x in itens if x.message_id == message_id)

    async def comandas_whatsapp(self) -> list[Comanda]:
        async with self.factory() as s:
            itens, _ = await build_uow(s).comandas.listar(
                FiltrosComanda(origem=OrigemComanda.WHATSAPP), 100, 0
            )
        return itens

    async def auditorias(self, acao: str) -> list[AuditLogModel]:
        async with self.factory() as s:
            r = await s.scalars(select(AuditLogModel).where(AuditLogModel.acao == acao))
            return list(r.all())


def assinar(corpo: bytes, segredo: str = SEGREDO_APP) -> str:
    return "sha256=" + hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()


def payload_texto(
    texto: str, *, message_id: str = "wamid.abc", wa_id: str = WA_ID, nome: str = "Maria"
) -> dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "contacts": [{"wa_id": wa_id, "profile": {"name": nome}}],
                            "messages": [
                                {
                                    "id": message_id,
                                    "from": wa_id,
                                    "type": "text",
                                    "text": {"body": texto},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def corpo_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload).encode()


def extrair(payload: Any) -> list[MensagemEntrada]:
    return extrair_mensagens(payload)


Tarefa = Callable[[str], Awaitable[None]]
