from datetime import timedelta

from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.sessao import Relogio, agora_utc
from app.domain.dispositivos.entidades import Dispositivo, hash_segredo
from app.domain.exceptions import TokenInvalido
from app.domain.usuarios.entities import Papel, Usuario

_PAPEIS = (Papel.ADMIN, Papel.GERENTE, Papel.ATENDENTE, Papel.CAIXA)
_INTERVALO_USO = timedelta(minutes=1)  # evita uma escrita por requisição


class AutenticarDispositivo:
    """Valida o token do celular. Vale enquanto o dispositivo não for revogado e o usuário que
    gerou o QR continuar ativo e operador (desativar o usuário derruba os celulares dele)."""

    def __init__(self, uow: UnitOfWork, relogio: Relogio = agora_utc) -> None:
        self._uow = uow
        self._relogio = relogio

    async def executar(self, token: str) -> tuple[Dispositivo, Usuario]:
        dispositivo = await self._uow.dispositivos.obter_por_token_hash(hash_segredo(token))
        if dispositivo is None:
            raise TokenInvalido
        dono = await self._uow.usuarios.obter_por_id(dispositivo.usuario_id)
        if dono is None or not dono.ativo or dono.papel not in _PAPEIS:
            raise TokenInvalido
        agora = self._relogio()
        if dispositivo.ultimo_uso_em is None or agora - dispositivo.ultimo_uso_em > _INTERVALO_USO:
            await self._uow.dispositivos.registrar_uso(dispositivo.id, agora)
            await self._uow.commit()
        return dispositivo, dono
