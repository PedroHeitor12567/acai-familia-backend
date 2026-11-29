"""Bot do WhatsApp em PostgreSQL real: entrega concorrente e rollback total.

Os dados são commitados de verdade (as sessões concorrentes precisam enxergá-los) e removidos no
fim. Só roda com `TEST_DATABASE_URL` (schema migrado pelo Alembic).
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.bot.ports import FiltrosMensagem
from app.application.bot.use_cases.receber_mensagem import ReceberMensagens
from app.bootstrap.container import build_uow
from app.domain.bot.entidades import MensagemEntrada, StatusMensagem
from app.domain.cardapio.entities import Adicional, Categoria, Produto, ProdutoTamanho, Tamanho
from app.infrastructure.persistence.auditoria.models import AuditLogModel
from app.infrastructure.persistence.bot.models import ConversaWhatsappModel, WhatsappMensagemModel
from app.infrastructure.persistence.cardapio.models import (
    AdicionalModel,
    CategoriaModel,
    ProdutoModel,
    ProdutoTamanhoModel,
    TamanhoModel,
)
from app.infrastructure.persistence.comandas.models import ComandaModel
from app.infrastructure.persistence.comandas.repository import SqlAlchemyComandaRepository
from tests.bot_helpers import Bot, FakeInterpretador, pedido, so_intencao

pytestmark = pytest.mark.postgres

D = Decimal
Factory = async_sessionmaker[AsyncSession]


@dataclass
class CenarioBot:
    factory: Factory
    wa_id: str
    produto_id: int
    tamanho_id: int

    def bot(self, interpretador: FakeInterpretador) -> Bot:
        return Bot(self.factory, interpretador)

    async def comandas(self) -> int:
        async with self.factory() as s:
            total = await s.scalar(
                select(func.count())
                .select_from(ComandaModel)
                .where(ComandaModel.cliente_contato == self.wa_id)
            )
        return total or 0

    async def mensagens(self) -> int:
        async with self.factory() as s:
            total = await s.scalar(
                select(func.count())
                .select_from(WhatsappMensagemModel)
                .where(WhatsappMensagemModel.wa_id == self.wa_id)
            )
        return total or 0


@pytest.fixture
async def cenario(pg_factory: Factory) -> AsyncIterator[CenarioBot]:
    sufixo = uuid.uuid4().hex[:8]
    wa_id = f"55119{uuid.uuid4().int % 10**8:08d}"
    async with pg_factory() as s:
        uow = build_uow(s)
        categoria = await uow.cardapio.adicionar_categoria(Categoria(f"Cat-{sufixo}"))
        tamanho = await uow.cardapio.adicionar_tamanho(Tamanho(f"Tam-{sufixo}"))
        produto = await uow.cardapio.adicionar_produto(
            Produto(f"Prod-{sufixo}", categoria.id_persistido)
        )
        await uow.cardapio.definir_preco(
            ProdutoTamanho(produto.id_persistido, tamanho.id_persistido, D("18.90"))
        )
        adicional = await uow.cardapio.adicionar_adicional(Adicional(f"Ad-{sufixo}", D("2.50")))
        await s.commit()
    try:
        yield CenarioBot(pg_factory, wa_id, produto.id_persistido, tamanho.id_persistido)
    finally:
        async with pg_factory() as s:
            ids = (
                await s.scalars(
                    select(ComandaModel.id).where(ComandaModel.cliente_contato == wa_id)
                )
            ).all()
            await s.execute(
                delete(WhatsappMensagemModel).where(WhatsappMensagemModel.wa_id == wa_id)
            )
            await s.execute(
                delete(AuditLogModel).where(
                    AuditLogModel.acao == "abrir_via_whatsapp",
                    AuditLogModel.entidade_id.in_([str(i) for i in ids]),
                )
            )
            await s.execute(delete(ComandaModel).where(ComandaModel.cliente_contato == wa_id))
            await s.execute(
                delete(ConversaWhatsappModel).where(ConversaWhatsappModel.wa_id == wa_id)
            )
            await s.execute(
                delete(ProdutoTamanhoModel).where(ProdutoTamanhoModel.produto_id == produto.id)
            )
            await s.execute(delete(ProdutoModel).where(ProdutoModel.id == produto.id))
            await s.execute(delete(TamanhoModel).where(TamanhoModel.id == tamanho.id))
            await s.execute(delete(AdicionalModel).where(AdicionalModel.id == adicional.id))
            await s.execute(delete(CategoriaModel).where(CategoriaModel.id == categoria.id))
            await s.commit()


async def test_entrega_concorrente_do_mesmo_message_id_grava_uma_vez(cenario: CenarioBot) -> None:
    mensagem = MensagemEntrada("wamid.pg.concorrente-" + cenario.wa_id, cenario.wa_id, "text", "oi")

    async def entregar() -> int:
        async with cenario.factory() as s:
            novas = await ReceberMensagens(build_uow(s), lambda _: [mensagem], True).executar({})
        return len(novas)

    novas = await asyncio.gather(*[entregar() for _ in range(10)])
    assert sum(novas) == 1  # a Meta reenviou 10 vezes em paralelo: só uma é processada
    assert await cenario.mensagens() == 1


async def test_processamento_concorrente_da_mesma_confirmacao_cria_uma_comanda(
    cenario: CenarioBot,
) -> None:
    ia = FakeInterpretador(pedido(cenario.produto_id, cenario.tamanho_id), so_intencao("confirmar"))
    bot = cenario.bot(ia)
    await bot.enviar("um açaí", wa_id=cenario.wa_id)

    mid = "wamid.pg.confirmar-" + cenario.wa_id
    mensagem = MensagemEntrada(mid, cenario.wa_id, "text", "sim", "Cliente PG")
    async with cenario.factory() as s:
        await ReceberMensagens(build_uow(s), lambda _: [mensagem], True).executar({})
    await asyncio.gather(*[bot.processar(mid) for _ in range(8)])  # 8 workers, 1 mensagem

    assert await cenario.comandas() == 1
    async with cenario.factory() as s:
        [registro] = [
            m
            for m in (await build_uow(s).bot.listar_mensagens(FiltrosMensagem(), 100, 0))[0]
            if m.message_id == mid
        ]
    assert registro.status is StatusMensagem.PROCESSADA and registro.comanda_id is not None


async def test_erro_no_segundo_item_desfaz_tudo(
    cenario: CenarioBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    dois = pedido(cenario.produto_id, cenario.tamanho_id)
    dois["itens"].append(dict(dois["itens"][0]))
    bot = cenario.bot(FakeInterpretador(dois, so_intencao("confirmar")))
    await bot.enviar("dois açaís", wa_id=cenario.wa_id)

    auditorias_antes = await _auditorias_do_bot(cenario.factory)
    original = SqlAlchemyComandaRepository.adicionar_item
    chamadas = {"n": 0}

    async def quebra_no_segundo(self, comanda_id, item):  # type: ignore[no-untyped-def]
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise RuntimeError("falha forçada")
        return await original(self, comanda_id, item)

    monkeypatch.setattr(SqlAlchemyComandaRepository, "adicionar_item", quebra_no_segundo)
    await bot.enviar("sim", wa_id=cenario.wa_id)

    assert await cenario.comandas() == 0  # rollback total: nenhuma comanda parcial
    assert await _auditorias_do_bot(cenario.factory) == auditorias_antes


async def _auditorias_do_bot(factory: Factory) -> int:
    async with factory() as s:
        total = await s.scalar(
            select(func.count())
            .select_from(AuditLogModel)
            .where(AuditLogModel.acao == "abrir_via_whatsapp")
        )
    return total or 0
