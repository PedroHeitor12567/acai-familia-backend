"""Refresh token em PostgreSQL real: rotação concorrente com o mesmo token.

Os dados são commitados de verdade (as sessões concorrentes precisam enxergá-los) e removidos no
fim. Só roda com `TEST_DATABASE_URL` (schema migrado pelo Alembic).
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.usuarios.sessao import emitir_par
from app.application.usuarios.use_cases.renovar_token import RenovarToken
from app.bootstrap.container import build_token_service, build_uow, get_hasher
from app.config import get_settings
from app.domain.exceptions import TokenInvalido
from app.domain.usuarios.entities import Papel, Usuario
from app.infrastructure.persistence.auditoria.models import AuditLogModel
from app.infrastructure.persistence.seguranca.models import RefreshTokenModel
from app.infrastructure.persistence.usuarios.models import UsuarioModel
from app.infrastructure.persistence.usuarios.repository import SqlAlchemyUsuarioRepository

pytestmark = pytest.mark.postgres

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture
async def usuario_id(pg_factory: Factory) -> AsyncIterator[int]:
    async with pg_factory() as s:
        u = await SqlAlchemyUsuarioRepository(s).adicionar(
            Usuario(
                nome="Concorrente",
                email=f"{uuid.uuid4().hex}@acai.com",
                senha_hash=await get_hasher().hash("senha-forte-123"),
                papel=Papel.CAIXA,
            )
        )
        await s.commit()
        uid = u.id_persistido
    yield uid
    async with pg_factory() as s:
        await s.execute(delete(RefreshTokenModel).where(RefreshTokenModel.usuario_id == uid))
        await s.execute(delete(AuditLogModel).where(AuditLogModel.usuario_id == uid))
        await s.execute(delete(UsuarioModel).where(UsuarioModel.id == uid))
        await s.commit()


async def test_refresh_concorrente_com_o_mesmo_token_tem_um_unico_sucesso(
    pg_factory: Factory, usuario_id: int
) -> None:
    tokens = build_token_service(get_settings())
    async with pg_factory() as s:
        usuario = await build_uow(s).usuarios.obter_por_id(usuario_id)
        assert usuario is not None
        uow = build_uow(s)
        par = await emitir_par(uow, tokens, usuario, None, datetime.now(UTC))
        await uow.commit()

    async def tentar() -> bool:
        async with pg_factory() as s:
            try:
                await RenovarToken(build_uow(s), tokens).executar(par.refresh_token)
            except TokenInvalido:
                return False
            return True

    resultados = await asyncio.gather(*(tentar() for _ in range(8)))
    assert sum(resultados) == 1

    async with pg_factory() as s:
        linhas = list(
            await s.scalars(
                select(RefreshTokenModel).where(RefreshTokenModel.usuario_id == usuario_id)
            )
        )
    # o segundo em diante caiu no reuso e revogou a família inteira (inclusive o token novo)
    assert len({m.familia_id for m in linhas}) == 1
    assert all(m.revogado_em is not None for m in linhas)
