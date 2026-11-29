"""Fila do bot em PostgreSQL real: dois workers, `SKIP LOCKED`, ordem por cliente e rollback.

Os dados são commitados de verdade (os workers concorrentes precisam enxergá-los) e removidos no
fim. Só roda com `TEST_DATABASE_URL` (schema migrado pelo Alembic).
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.bot.use_cases.receber_mensagem import ReceberMensagens
from app.application.bot.use_cases.worker import ReivindicarEProcessar
from app.bootstrap.container import build_processar_mensagem, build_uow, build_uow_factory
from app.config import Settings
from app.domain.bot.entidades import CardapioAtivo, MensagemEntrada
from app.infrastructure.bot_limites import ContadorGeminiDiario, LimitadorJanelaDeslizante
from app.infrastructure.persistence.auditoria.models import AuditLogModel
from app.infrastructure.persistence.bot.models import ConversaWhatsappModel, WhatsappMensagemModel
from app.infrastructure.persistence.comandas.models import ComandaModel
from app.infrastructure.persistence.comandas.repository import SqlAlchemyComandaRepository
from tests.bot_helpers import FakeMensageiro, FakeNotificador, pedido, so_intencao
from tests.integration.test_postgres_bot import CenarioBot, cenario  # noqa: F401

pytestmark = pytest.mark.postgres

Factory = async_sessionmaker[AsyncSession]


class InterpretadorPorTexto:
    """Decide pelo texto (a ordem de chamada não é determinística com dois workers)."""

    def __init__(self, produto_id: int, tamanho_id: int, atraso_s: float = 0.0) -> None:
        self._pedido = pedido(produto_id, tamanho_id)
        self._atraso = atraso_s
        self.em_voo = 0
        self.max_em_voo = 0
        self.ordem: list[str] = []

    async def interpretar(self, texto: str, cardapio: CardapioAtivo) -> Any:
        self.em_voo += 1
        self.max_em_voo = max(self.max_em_voo, self.em_voo)
        self.ordem.append(texto)
        try:
            await asyncio.sleep(self._atraso)
            return self._pedido if texto.startswith("quero") else so_intencao("confirmar")
        finally:
            self.em_voo -= 1


class Equipe:
    def __init__(self, c: CenarioBot, interpretador: Any, *, repetir: bool = True) -> None:
        self.c = c
        self.mensageiro = FakeMensageiro()
        self.notificador = FakeNotificador()
        settings = Settings(  # type: ignore[call-arg]
            _env_file=None,
            database_url="sqlite+aiosqlite:///:memory:",
            secret_key="x" * 40,
            environment="test",
            bot_ativo=True,
        )
        limitador = LimitadorJanelaDeslizante(1000, 600)
        contador = ContadorGeminiDiario(10_000)
        self.passo = ReivindicarEProcessar(
            build_uow_factory(c.factory),
            lambda uow: build_processar_mensagem(
                uow,
                settings,
                self.mensageiro,
                interpretador,
                self.notificador,
                limitador,
                contador,
                repetir_falhas=repetir,
            ),
        )

    async def receber(self, wa_id: str, message_id: str, texto: str) -> None:
        async with self.c.factory() as s:
            await ReceberMensagens(
                build_uow(s), lambda _: [MensagemEntrada(message_id, wa_id, "text", texto)], True
            ).executar({})

    async def abertas(self, wa_ids: list[str]) -> int:
        async with self.c.factory() as s:
            return int(
                await s.scalar(
                    select(func.count())
                    .select_from(WhatsappMensagemModel)
                    .where(
                        WhatsappMensagemModel.wa_id.in_(wa_ids),
                        WhatsappMensagemModel.status.in_(("recebida", "processando")),
                    )
                )
                or 0
            )

    async def drenar(self, wa_ids: list[str], workers: int = 2) -> None:
        async def worker() -> None:
            for _ in range(400):
                if not await self.passo.executar():
                    if await self.abertas(wa_ids) == 0:
                        return
                    await asyncio.sleep(0.02)

        await asyncio.wait_for(asyncio.gather(*(worker() for _ in range(workers))), timeout=60)


async def _limpar(factory: Factory, wa_ids: list[str]) -> None:
    async with factory() as s:
        ids = (
            await s.scalars(select(ComandaModel.id).where(ComandaModel.cliente_contato.in_(wa_ids)))
        ).all()
        await s.execute(
            delete(WhatsappMensagemModel).where(WhatsappMensagemModel.wa_id.in_(wa_ids))
        )
        await s.execute(
            delete(AuditLogModel).where(
                AuditLogModel.acao == "abrir_via_whatsapp",
                AuditLogModel.entidade_id.in_([str(i) for i in ids]),
            )
        )
        await s.execute(delete(ComandaModel).where(ComandaModel.cliente_contato.in_(wa_ids)))
        await s.execute(
            delete(ConversaWhatsappModel).where(ConversaWhatsappModel.wa_id.in_(wa_ids))
        )
        await s.commit()


@pytest.fixture
async def numeros(cenario: CenarioBot) -> AsyncIterator[list[str]]:  # noqa: F811
    ids = [f"55119{uuid.uuid4().int % 10**8:08d}" for _ in range(6)]
    yield ids
    await _limpar(cenario.factory, ids)


async def test_dois_workers_processam_cada_mensagem_exatamente_uma_vez(
    cenario: CenarioBot,  # noqa: F811
    numeros: list[str],
) -> None:
    equipe = Equipe(cenario, InterpretadorPorTexto(cenario.produto_id, cenario.tamanho_id, 0.01))
    for n in numeros:
        await equipe.receber(n, f"quero-{n}", "quero um açaí")
        await equipe.receber(n, f"sim-{n}", "sim")
    await equipe.drenar(numeros)

    async with cenario.factory() as s:
        comandas = await s.scalar(
            select(func.count())
            .select_from(ComandaModel)
            .where(ComandaModel.cliente_contato.in_(numeros))
        )
        msgs = list(
            await s.scalars(
                select(WhatsappMensagemModel).where(WhatsappMensagemModel.wa_id.in_(numeros))
            )
        )
    # Se "sim" passasse na frente de "quero", não haveria rascunho e nenhuma comanda nasceria.
    assert comandas == len(numeros)
    assert len(msgs) == 2 * len(numeros)
    assert {m.status for m in msgs} == {"processada"} and {m.tentativas for m in msgs} == {1}


async def test_mesmo_numero_nunca_roda_em_paralelo_e_mantem_a_ordem(
    cenario: CenarioBot,  # noqa: F811
    numeros: list[str],
) -> None:
    interp = InterpretadorPorTexto(cenario.produto_id, cenario.tamanho_id, atraso_s=0.1)
    equipe = Equipe(cenario, interp)
    n = numeros[0]
    await equipe.receber(n, f"a-{n}", "quero um açaí")
    await equipe.receber(n, f"b-{n}", "sim")
    await equipe.drenar([n])
    assert interp.max_em_voo == 1  # dois workers, mas as mensagens do número nunca se sobrepõem
    assert interp.ordem == ["quero um açaí", "sim"]


async def test_falha_no_meio_faz_rollback_total_e_esgota_as_tentativas(
    cenario: CenarioBot,  # noqa: F811
    numeros: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chamadas = {"n": 0}
    original = SqlAlchemyComandaRepository.adicionar_item

    async def quebra_no_segundo(self: SqlAlchemyComandaRepository, *a: Any, **k: Any) -> Any:
        chamadas["n"] += 1
        if chamadas["n"] % 2 == 0:
            raise RuntimeError("falha forçada depois do 1º item")
        return await original(self, *a, **k)

    n = numeros[0]
    dois_itens = pedido(cenario.produto_id, cenario.tamanho_id)
    dois_itens["itens"] = dois_itens["itens"] * 2
    from tests.bot_helpers import FakeInterpretador

    equipe = Equipe(cenario, FakeInterpretador(dois_itens, so_intencao("confirmar")))
    await equipe.receber(n, f"a-{n}", "quero dois")
    await equipe.drenar([n], workers=1)
    monkeypatch.setattr(SqlAlchemyComandaRepository, "adicionar_item", quebra_no_segundo)
    await equipe.receber(n, f"b-{n}", "sim")
    await equipe.drenar([n], workers=1)

    async with cenario.factory() as s:
        comandas = await s.scalar(
            select(func.count()).select_from(ComandaModel).where(ComandaModel.cliente_contato == n)
        )
        b = await s.scalar(
            select(WhatsappMensagemModel).where(WhatsappMensagemModel.message_id == f"b-{n}")
        )
    assert comandas == 0  # nenhuma comanda parcial
    assert b is not None and b.status == "falhou" and b.erro == "tentativas_esgotadas"
    assert b.tentativas == 3
    assert "falha_processamento" in equipe.notificador.tipos
