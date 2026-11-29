from app.application.unit_of_work import UnitOfWork
from app.domain.dispositivos.entidades import AssinaturaPush, Dispositivo


class SalvarPush:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def executar(self, dispositivo: Dispositivo, assinatura: AssinaturaPush) -> None:
        await self._uow.dispositivos.salvar_push(dispositivo.id, assinatura)
        await self._uow.commit()


class RemoverPush:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def executar(self, dispositivo: Dispositivo) -> None:
        await self._uow.dispositivos.remover_push(dispositivo.id)
        await self._uow.commit()
