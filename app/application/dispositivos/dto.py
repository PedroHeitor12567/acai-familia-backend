from dataclasses import dataclass
from datetime import datetime

from app.domain.dispositivos.entidades import Dispositivo


@dataclass(frozen=True)
class PareamentoGerado:
    codigo: str
    expira_em: datetime


@dataclass(frozen=True)
class DispositivoPareado:
    token: str
    dispositivo: Dispositivo
