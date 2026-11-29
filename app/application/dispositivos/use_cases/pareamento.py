from app.application.dispositivos.dto import DispositivoPareado, PareamentoGerado
from app.application.shared.permissoes import exigir_operador_comanda
from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.sessao import Relogio, agora_utc
from app.domain.dispositivos.entidades import (
    TTL_CODIGO,
    Dispositivo,
    gerar_segredo,
    hash_segredo,
    normalizar_nome,
)
from app.domain.exceptions import CodigoPareamentoInvalido, DispositivoNaoEncontrado
from app.domain.usuarios.entities import Usuario


class GerarPareamento:
    """Gera o código que vai no QR: uso único e válido por poucos minutos."""

    def __init__(self, uow: UnitOfWork, relogio: Relogio = agora_utc) -> None:
        self._uow = uow
        self._relogio = relogio

    async def executar(self, ator: Usuario) -> PareamentoGerado:
        exigir_operador_comanda(ator)
        if ator.id is None:
            raise ValueError("usuário sem id")
        agora = self._relogio()
        codigo = gerar_segredo()
        expira_em = agora + TTL_CODIGO
        await self._uow.dispositivos.criar_pareamento(
            ator.id, hash_segredo(codigo), agora, expira_em
        )
        await self._uow.commit()
        return PareamentoGerado(codigo=codigo, expira_em=expira_em)


class ConfirmarPareamento:
    """O celular troca o código do QR pelo próprio token (devolvido uma única vez)."""

    def __init__(self, uow: UnitOfWork, relogio: Relogio = agora_utc) -> None:
        self._uow = uow
        self._relogio = relogio

    async def executar(self, codigo: str, nome: str | None) -> DispositivoPareado:
        token = gerar_segredo()
        dispositivo = await self._uow.dispositivos.consumir_codigo(
            hash_segredo(codigo), hash_segredo(token), normalizar_nome(nome), self._relogio()
        )
        if dispositivo is None:
            await self._uow.rollback()
            raise CodigoPareamentoInvalido
        await self._uow.auditoria.registrar(
            dispositivo.usuario_id,
            "parear_dispositivo",
            "dispositivo",
            str(dispositivo.id),
            {"nome": dispositivo.nome},
        )
        await self._uow.commit()
        return DispositivoPareado(token=token, dispositivo=dispositivo)


class ListarDispositivos:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def executar(self, ator: Usuario) -> list[Dispositivo]:
        exigir_operador_comanda(ator)
        return await self._uow.dispositivos.listar()


class RevogarDispositivo:
    def __init__(self, uow: UnitOfWork, relogio: Relogio = agora_utc) -> None:
        self._uow = uow
        self._relogio = relogio

    async def executar(self, ator: Usuario, dispositivo_id: int) -> None:
        exigir_operador_comanda(ator)
        if not await self._uow.dispositivos.revogar(dispositivo_id, self._relogio()):
            raise DispositivoNaoEncontrado
        await self._uow.auditoria.registrar(
            ator.id, "revogar_dispositivo", "dispositivo", str(dispositivo_id), None
        )
        await self._uow.commit()
