from datetime import UTC, datetime

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.dispositivos.entidades import AssinaturaPush, Dispositivo
from app.infrastructure.persistence.dispositivos.models import DispositivoModel
from app.infrastructure.persistence.usuarios.models import UsuarioModel


def _utc(valor: datetime) -> datetime:
    """SQLite devolve datas sem fuso; o domínio trabalha em UTC."""
    return valor if valor.tzinfo is not None else valor.replace(tzinfo=UTC)


def _para_dominio(m: DispositivoModel) -> Dispositivo:
    return Dispositivo(
        id=m.id,
        usuario_id=m.usuario_id,
        nome=m.nome or "",
        pareado_em=_utc(m.pareado_em) if m.pareado_em else _utc(m.criado_em),
        ultimo_uso_em=_utc(m.ultimo_uso_em) if m.ultimo_uso_em else None,
        push_ativo=m.push_endpoint is not None,
    )


_PAREADO_E_VIVO = and_(
    DispositivoModel.token_hash.is_not(None), DispositivoModel.revogado_em.is_(None)
)


class SqlAlchemyDispositivoRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def criar_pareamento(
        self, usuario_id: int, codigo_hash: str, criado_em: datetime, expira_em: datetime
    ) -> None:
        self._s.add(
            DispositivoModel(
                usuario_id=usuario_id,
                codigo_hash=codigo_hash,
                codigo_expira_em=expira_em,
                criado_em=criado_em,
            )
        )
        await self._s.flush()

    async def consumir_codigo(
        self, codigo_hash: str, token_hash: str, nome: str, agora: datetime
    ) -> Dispositivo | None:
        """O UPDATE condicional é o que garante o uso único: só uma chamada vê `rowcount == 1`."""
        resultado = await self._s.execute(
            update(DispositivoModel)
            .where(
                DispositivoModel.codigo_hash == codigo_hash,
                DispositivoModel.token_hash.is_(None),
                DispositivoModel.revogado_em.is_(None),
                DispositivoModel.codigo_expira_em > agora,
            )
            .values(
                token_hash=token_hash,
                nome=nome,
                pareado_em=agora,
                codigo_hash=None,
                codigo_expira_em=None,
            )
        )
        if not resultado.rowcount:  # type: ignore[attr-defined]
            return None
        m = await self._s.scalar(
            select(DispositivoModel)
            .where(DispositivoModel.token_hash == token_hash)
            .execution_options(populate_existing=True)
        )
        return _para_dominio(m) if m is not None else None

    async def obter_por_token_hash(self, token_hash: str) -> Dispositivo | None:
        m = await self._s.scalar(
            select(DispositivoModel).where(
                DispositivoModel.token_hash == token_hash, _PAREADO_E_VIVO
            )
        )
        return _para_dominio(m) if m is not None else None

    async def listar(self) -> list[Dispositivo]:
        linhas = await self._s.scalars(
            select(DispositivoModel).where(_PAREADO_E_VIVO).order_by(DispositivoModel.id)
        )
        return [_para_dominio(m) for m in linhas]

    async def revogar(self, dispositivo_id: int, agora: datetime) -> bool:
        resultado = await self._s.execute(
            update(DispositivoModel)
            .where(
                DispositivoModel.id == dispositivo_id,
                DispositivoModel.token_hash.is_not(None),
                DispositivoModel.revogado_em.is_(None),
            )
            .values(revogado_em=agora, push_endpoint=None, push_p256dh=None, push_auth=None)
        )
        return bool(resultado.rowcount)  # type: ignore[attr-defined]

    async def registrar_uso(self, dispositivo_id: int, agora: datetime) -> None:
        await self._s.execute(
            update(DispositivoModel)
            .where(DispositivoModel.id == dispositivo_id)
            .values(ultimo_uso_em=agora)
        )

    async def salvar_push(self, dispositivo_id: int, assinatura: AssinaturaPush) -> None:
        # O mesmo navegador não deve receber o aviso por dois dispositivos.
        await self.remover_push_por_endpoint(assinatura.endpoint)
        await self._s.execute(
            update(DispositivoModel)
            .where(DispositivoModel.id == dispositivo_id)
            .values(
                push_endpoint=assinatura.endpoint,
                push_p256dh=assinatura.p256dh,
                push_auth=assinatura.auth,
            )
        )

    async def remover_push(self, dispositivo_id: int) -> None:
        await self._s.execute(
            update(DispositivoModel)
            .where(DispositivoModel.id == dispositivo_id)
            .values(push_endpoint=None, push_p256dh=None, push_auth=None)
        )

    async def listar_pushes(self) -> list[AssinaturaPush]:
        linhas = await self._s.execute(
            select(
                DispositivoModel.push_endpoint,
                DispositivoModel.push_p256dh,
                DispositivoModel.push_auth,
            )
            .join(UsuarioModel, UsuarioModel.id == DispositivoModel.usuario_id)
            .where(
                _PAREADO_E_VIVO,
                DispositivoModel.push_endpoint.is_not(None),
                UsuarioModel.ativo.is_(True),
            )
        )
        return [
            AssinaturaPush(endpoint=e, p256dh=p, auth=a)
            for e, p, a in linhas
            if e is not None and p is not None and a is not None
        ]

    async def remover_push_por_endpoint(self, endpoint: str) -> None:
        await self._s.execute(
            update(DispositivoModel)
            .where(DispositivoModel.push_endpoint == endpoint)
            .values(push_endpoint=None, push_p256dh=None, push_auth=None)
        )

    async def remover_vencidos(self, antes: datetime) -> int:
        resultado = await self._s.execute(
            delete(DispositivoModel).where(
                or_(
                    and_(
                        DispositivoModel.token_hash.is_(None),
                        DispositivoModel.codigo_expira_em < antes,
                    ),
                    DispositivoModel.revogado_em < antes,
                )
            )
        )
        return int(resultado.rowcount or 0)  # type: ignore[attr-defined]
