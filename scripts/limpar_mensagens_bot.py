"""Retenção LGPD do bot: anula o `texto` das mensagens do WhatsApp mais antigas que
`BOT_RETENCAO_DIAS` (padrão 30). Mantém `message_id`, status e vínculo com a comanda, então a
idempotência e a auditoria continuam valendo.

Uso: python -m scripts.limpar_mensagens_bot   (agende, por exemplo, uma vez por dia)
"""

import asyncio
from datetime import UTC, datetime, timedelta

from app.bootstrap.container import abrir_sessao, build_uow
from app.config import get_settings


async def limpar(agora: datetime | None = None, dias: int | None = None) -> int:
    dias = dias if dias is not None else get_settings().bot_retencao_dias
    limite = (agora or datetime.now(UTC)) - timedelta(days=dias)
    async with abrir_sessao() as sessao:
        uow = build_uow(sessao)
        try:
            total = await uow.bot.anular_textos_antes(limite)
            await uow.commit()
        except Exception:
            await uow.rollback()
            raise
    return total


async def main() -> None:
    total = await limpar()
    print(f"Mensagens com texto apagado: {total}")


if __name__ == "__main__":
    asyncio.run(main())
