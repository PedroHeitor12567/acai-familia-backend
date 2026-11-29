from datetime import datetime
from typing import Protocol

from app.domain.dispositivos.entidades import AssinaturaPush, Dispositivo


class DispositivoRepository(Protocol):
    async def criar_pareamento(
        self, usuario_id: int, codigo_hash: str, criado_em: datetime, expira_em: datetime
    ) -> None: ...

    async def consumir_codigo(
        self, codigo_hash: str, token_hash: str, nome: str, agora: datetime
    ) -> Dispositivo | None:
        """Troca o código pelo token numa única instrução (uso único mesmo em corrida).
        `None` se o código for desconhecido, expirado ou já usado."""
        ...

    async def obter_por_token_hash(self, token_hash: str) -> Dispositivo | None:
        """Só dispositivos pareados e não revogados."""
        ...

    async def listar(self) -> list[Dispositivo]: ...

    async def revogar(self, dispositivo_id: int, agora: datetime) -> bool: ...

    async def registrar_uso(self, dispositivo_id: int, agora: datetime) -> None: ...

    async def salvar_push(self, dispositivo_id: int, assinatura: AssinaturaPush) -> None: ...

    async def remover_push(self, dispositivo_id: int) -> None: ...

    async def listar_pushes(self) -> list[AssinaturaPush]:
        """Assinaturas de dispositivos vivos cujo dono ainda está ativo."""
        ...

    async def remover_push_por_endpoint(self, endpoint: str) -> None: ...

    async def remover_vencidos(self, antes: datetime) -> int:
        """Apaga pareamentos nunca confirmados e vencidos, e os revogados antes de `antes`."""
        ...
