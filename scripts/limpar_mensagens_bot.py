"""Retenção LGPD do bot: anula o `texto` das mensagens do WhatsApp mais antigas que
`BOT_RETENCAO_DIAS` (padrão 30). Mantém `message_id`, status e vínculo com a comanda, então a
idempotência e a auditoria continuam valendo.

Uso: python -m scripts.limpar_mensagens_bot

Desde a Fase 6 o worker (`python -m app.worker`) roda a mesma retenção sozinho a cada
`MANUTENCAO_INTERVALO_MIN`; o script continua útil para rodar à mão.
"""

import asyncio
from datetime import UTC, datetime

from app.application.bot.use_cases.worker import aplicar_retencao
from app.bootstrap.container import abrir_sessao, build_uow
from app.config import get_settings


async def limpar(agora: datetime | None = None, dias: int | None = None) -> int:
    dias = dias if dias is not None else get_settings().bot_retencao_dias
    agora = agora or datetime.now(UTC)
    async with abrir_sessao() as sessao:
        uow = build_uow(sessao)
        try:
            total = await aplicar_retencao(uow, agora, dias)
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
