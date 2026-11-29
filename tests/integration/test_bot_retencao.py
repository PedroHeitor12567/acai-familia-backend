"""Retenção: o texto vencido é anulado, mas `message_id`/status continuam (idempotência)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.bot.ports import FiltrosMensagem
from app.bootstrap.container import build_uow
from app.domain.bot.entidades import MensagemEntrada
from tests.bot_helpers import WA_ID


async def test_anula_so_o_texto_vencido_e_mantem_a_idempotencia(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    agora = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    async with factory() as s:
        bot = build_uow(s).bot
        await bot.registrar_entrada(
            MensagemEntrada("wamid.velha", WA_ID, "text", "pedido antigo"),
            agora - timedelta(days=31),
        )
        await bot.registrar_entrada(
            MensagemEntrada("wamid.nova", WA_ID, "text", "pedido recente"),
            agora - timedelta(days=2),
        )
        await s.commit()

    async with factory() as s:
        bot = build_uow(s).bot
        assert await bot.anular_textos_antes(agora - timedelta(days=30)) == 1
        await s.commit()

    async with factory() as s:
        bot = build_uow(s).bot
        itens, total = await bot.listar_mensagens(FiltrosMensagem(), 10, 0)
        por_id = {m.message_id: m for m in itens}
        assert total == 2 and por_id["wamid.velha"].texto is None
        assert por_id["wamid.nova"].texto == "pedido recente"
        # a mesma mensagem reentregue continua sendo reconhecida como duplicada
        reentrega = MensagemEntrada("wamid.velha", WA_ID, "text", "pedido antigo")
        assert await bot.registrar_entrada(reentrega, agora) is False
        assert await bot.anular_textos_antes(agora - timedelta(days=30)) == 0  # idempotente
