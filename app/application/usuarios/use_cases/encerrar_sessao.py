from app.application.seguranca.ports import TokenService
from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.sessao import Relogio, agora_utc
from app.domain.exceptions import TokenInvalido
from app.domain.seguranca.refresh import MotivoRevogacao
from app.domain.usuarios.entities import Usuario


async def revogar_sessoes(
    uow: UnitOfWork,
    usuario_id: int,
    motivo: MotivoRevogacao,
    ator_id: int | None,
    agora: Relogio = agora_utc,
) -> int:
    """Revoga todas as famílias do usuário e audita (sem token). Não faz commit: roda na
    transação do caso de uso que a dispara (senha, desativação, papel)."""
    familias = await uow.refresh_tokens.revogar_do_usuario(usuario_id, motivo, agora())
    if familias:
        await uow.auditoria.registrar(
            ator_id,
            "revogar_sessoes",
            "usuario",
            str(usuario_id),
            {"motivo": str(motivo), "familias": familias},
        )
    return familias


class Logout:
    """Encerra a família do refresh enviado. Idempotente: token inválido ou desconhecido
    também termina sem erro."""

    def __init__(self, uow: UnitOfWork, tokens: TokenService, relogio: Relogio = agora_utc) -> None:
        self._uow = uow
        self._tokens = tokens
        self._relogio = relogio

    async def executar(self, refresh_token: str) -> None:
        try:
            claims = self._tokens.decodificar(refresh_token, "refresh")
        except TokenInvalido:
            return
        if claims.jti is None:
            return
        registro = await self._uow.refresh_tokens.obter_para_atualizar(claims.jti)
        if registro is None:
            return
        revogadas = await self._uow.refresh_tokens.revogar_familia(
            registro.familia_id, MotivoRevogacao.LOGOUT, self._relogio()
        )
        if revogadas:
            await self._uow.auditoria.registrar(
                registro.usuario_id, "logout", "usuario", str(registro.usuario_id), None
            )
        await self._uow.commit()


class LogoutTodos:
    def __init__(self, uow: UnitOfWork, relogio: Relogio = agora_utc) -> None:
        self._uow = uow
        self._relogio = relogio

    async def executar(self, ator: Usuario) -> None:
        familias = await self._uow.refresh_tokens.revogar_do_usuario(
            ator.id_persistido, MotivoRevogacao.LOGOUT_TODOS, self._relogio()
        )
        await self._uow.auditoria.registrar(
            ator.id_persistido,
            "logout_todos",
            "usuario",
            str(ator.id_persistido),
            {"familias": familias},
        )
        await self._uow.commit()
