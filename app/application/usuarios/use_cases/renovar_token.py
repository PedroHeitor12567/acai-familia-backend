from app.application.seguranca.ports import TokenService
from app.application.shared import telemetria
from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.dto import TokenPar
from app.application.usuarios.sessao import Relogio, agora_utc, emitir_par
from app.domain.exceptions import TokenInvalido
from app.domain.seguranca.refresh import Decisao, MotivoRevogacao, decidir_renovacao


class RenovarToken:
    """Troca um refresh válido por um novo par (rotação) numa única transação.

    Cada refresh vale uma vez. Reutilizar um já usado ou revogado revoga a família inteira e
    audita. Todo motivo de falha devolve o mesmo `TokenInvalido` (não vaza o motivo).
    """

    def __init__(self, uow: UnitOfWork, tokens: TokenService, relogio: Relogio = agora_utc) -> None:
        self._uow = uow
        self._tokens = tokens
        self._relogio = relogio

    async def executar(self, refresh_token: str) -> TokenPar:
        claims = self._tokens.decodificar(refresh_token, "refresh")
        if claims.jti is None:
            raise TokenInvalido
        agora = self._relogio()
        registro = await self._uow.refresh_tokens.obter_para_atualizar(claims.jti)
        decisao = decidir_renovacao(registro, agora)
        if registro is None or decisao is Decisao.INVALIDO:
            raise TokenInvalido
        if decisao is Decisao.REUSO:
            telemetria.contar("refresh_reuso")
            await self._uow.refresh_tokens.revogar_familia(
                registro.familia_id, MotivoRevogacao.REUSO, agora
            )
            await self._uow.auditoria.registrar(
                registro.usuario_id,
                "reuso_refresh_detectado",
                "usuario",
                str(registro.usuario_id),
                {"familia_id": registro.familia_id},
            )
            await self._uow.commit()
            raise TokenInvalido

        usuario = await self._uow.usuarios.obter_por_id(registro.usuario_id)
        if usuario is None or not usuario.ativo:
            await self._uow.refresh_tokens.revogar_familia(
                registro.familia_id, MotivoRevogacao.USUARIO_INATIVO, agora
            )
            await self._uow.commit()
            raise TokenInvalido

        await self._uow.refresh_tokens.marcar_usado(registro.jti, agora)
        par = await emitir_par(self._uow, self._tokens, usuario, registro.familia_id, agora)
        await self._uow.commit()
        return par
