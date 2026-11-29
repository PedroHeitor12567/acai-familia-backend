"""Emissão do par de tokens gravando o refresh na tabela (mesma transação do chamador)."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from app.application.seguranca.ports import TokenService
from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.dto import TokenPar
from app.domain.usuarios.entities import Usuario

Relogio = Callable[[], datetime]


def agora_utc() -> datetime:
    return datetime.now(UTC)


async def emitir_par(
    uow: UnitOfWork,
    tokens: TokenService,
    usuario: Usuario,
    familia_id: str | None,
    agora: datetime,
) -> TokenPar:
    """Cria access + refresh e grava o refresh (`familia_id=None` abre uma família nova).
    Não faz commit: quem chama decide a transação."""
    usuario_id = usuario.id_persistido
    refresh = tokens.emitir_refresh(usuario_id)
    await uow.refresh_tokens.adicionar(
        refresh.jti, usuario_id, familia_id or uuid.uuid4().hex, agora, refresh.expira_em
    )
    return TokenPar(
        access_token=tokens.criar_access(usuario_id, usuario.papel),
        refresh_token=refresh.token,
    )
