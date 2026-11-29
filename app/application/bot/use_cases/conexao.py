from app.application.bot.ports import ConexaoWhatsapp, EstadoConexao
from app.application.shared.permissoes import exigir_gestor
from app.application.unit_of_work import UnitOfWork
from app.domain.exceptions import ConexaoNaoSuportada
from app.domain.usuarios.entities import Usuario


def _exigir(conexao: ConexaoWhatsapp | None) -> ConexaoWhatsapp:
    if conexao is None:
        raise ConexaoNaoSuportada
    return conexao


class ObterConexao:
    def __init__(self, conexao: ConexaoWhatsapp | None) -> None:
        self._conexao = conexao

    async def executar(self, ator: Usuario) -> EstadoConexao:
        exigir_gestor(ator)
        return await _exigir(self._conexao).estado()


class IniciarConexao:
    """Cria a sessão e devolve o QR. Chame de novo para renovar o QR (ele expira em segundos)."""

    def __init__(self, uow: UnitOfWork, conexao: ConexaoWhatsapp | None) -> None:
        self._uow = uow
        self._conexao = conexao

    async def executar(self, ator: Usuario) -> EstadoConexao:
        exigir_gestor(ator)
        estado = await _exigir(self._conexao).iniciar()
        if estado.status == "conectado":
            await self._registrar(ator, "conectar_whatsapp")
        return estado

    async def _registrar(self, ator: Usuario, acao: str) -> None:
        try:
            await self._uow.auditoria.registrar(ator.id_persistido, acao, "bot", None, {})
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise


class DesconectarConexao:
    def __init__(self, uow: UnitOfWork, conexao: ConexaoWhatsapp | None) -> None:
        self._uow = uow
        self._conexao = conexao

    async def executar(self, ator: Usuario) -> None:
        exigir_gestor(ator)
        await _exigir(self._conexao).desconectar()
        try:
            await self._uow.auditoria.registrar(
                ator.id_persistido, "desconectar_whatsapp", "bot", None, {}
            )
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
