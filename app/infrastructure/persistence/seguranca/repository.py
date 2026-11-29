from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.seguranca.refresh import MotivoRevogacao, RefreshRegistro
from app.infrastructure.persistence.seguranca.models import RefreshTokenModel


def _utc(valor: datetime) -> datetime:
    """SQLite devolve datas sem fuso; o domínio trabalha em UTC."""
    return valor if valor.tzinfo is not None else valor.replace(tzinfo=UTC)


def _utc_ou_none(valor: datetime | None) -> datetime | None:
    return _utc(valor) if valor is not None else None


class SqlAlchemyRefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def adicionar(
        self,
        jti: str,
        usuario_id: int,
        familia_id: str,
        emitido_em: datetime,
        expira_em: datetime,
    ) -> None:
        self._s.add(
            RefreshTokenModel(
                jti=jti,
                usuario_id=usuario_id,
                familia_id=familia_id,
                emitido_em=emitido_em,
                expira_em=expira_em,
            )
        )
        await self._s.flush()

    async def obter_para_atualizar(self, jti: str) -> RefreshRegistro | None:
        """`SELECT ... FOR UPDATE`: serializa refresh simultâneos com o mesmo token."""
        m = await self._s.scalar(
            select(RefreshTokenModel)
            .where(RefreshTokenModel.jti == jti)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if m is None:
            return None
        return RefreshRegistro(
            jti=m.jti,
            usuario_id=m.usuario_id,
            familia_id=m.familia_id,
            expira_em=_utc(m.expira_em),
            usado_em=_utc_ou_none(m.usado_em),
            revogado_em=_utc_ou_none(m.revogado_em),
        )

    async def marcar_usado(self, jti: str, quando: datetime) -> None:
        await self._s.execute(
            update(RefreshTokenModel).where(RefreshTokenModel.jti == jti).values(usado_em=quando)
        )

    async def revogar_familia(
        self, familia_id: str, motivo: MotivoRevogacao, quando: datetime
    ) -> int:
        """Revoga as linhas ainda não revogadas da família; devolve quantas mudaram."""
        resultado = await self._s.execute(
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.familia_id == familia_id,
                RefreshTokenModel.revogado_em.is_(None),
            )
            .values(revogado_em=quando, motivo_revogacao=str(motivo))
        )
        return int(resultado.rowcount or 0)  # type: ignore[attr-defined]

    async def revogar_do_usuario(
        self, usuario_id: int, motivo: MotivoRevogacao, quando: datetime
    ) -> int:
        """Revoga todas as famílias do usuário; devolve quantas tinham sessão viva."""
        vivas = await self._s.scalar(
            select(func.count(func.distinct(RefreshTokenModel.familia_id))).where(
                RefreshTokenModel.usuario_id == usuario_id,
                RefreshTokenModel.revogado_em.is_(None),
                RefreshTokenModel.usado_em.is_(None),
                RefreshTokenModel.expira_em > quando,
            )
        )
        await self._s.execute(
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.usuario_id == usuario_id,
                RefreshTokenModel.revogado_em.is_(None),
            )
            .values(revogado_em=quando, motivo_revogacao=str(motivo))
        )
        return int(vivas or 0)

    async def remover_vencidos(self, antes: datetime) -> int:
        resultado = await self._s.execute(
            delete(RefreshTokenModel).where(RefreshTokenModel.expira_em < antes)
        )
        return int(resultado.rowcount or 0)  # type: ignore[attr-defined]
