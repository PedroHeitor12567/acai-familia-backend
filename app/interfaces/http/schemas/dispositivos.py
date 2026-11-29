from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.dispositivos.entidades import Dispositivo
from app.interfaces.http.schemas.base import EntradaEstrita


class PareamentoOut(BaseModel):
    """O front monta o QR com `<origem do front>/parear?c=<codigo>`; vale uma vez só."""

    codigo: str
    expira_em: datetime


class ConfirmarPareamentoIn(EntradaEstrita):
    codigo: str = Field(min_length=20, max_length=128)
    nome: str | None = Field(default=None, max_length=60, description="Ex.: Celular da Ana")


class DispositivoOut(BaseModel):
    id: int
    nome: str
    pareado_em: datetime
    ultimo_uso_em: datetime | None
    push_ativo: bool

    @classmethod
    def de_entidade(cls, d: Dispositivo) -> "DispositivoOut":
        return cls(
            id=d.id,
            nome=d.nome,
            pareado_em=d.pareado_em,
            ultimo_uso_em=d.ultimo_uso_em,
            push_ativo=d.push_ativo,
        )


class DispositivoPareadoOut(BaseModel):
    """O `token` aparece só aqui: o celular o guarda e envia em `Authorization: Bearer`."""

    token: str
    token_type: str = "bearer"  # noqa: S105
    dispositivo: DispositivoOut


class ChavePushOut(BaseModel):
    """`chave_publica` nula = o servidor não tem Web Push configurado (use só o SSE)."""

    chave_publica: str | None


class ChavesPushIn(EntradaEstrita):
    p256dh: str = Field(min_length=1, max_length=255)
    auth: str = Field(min_length=1, max_length=64)


class AssinaturaPushIn(EntradaEstrita):
    """Corpo de `PushSubscription.toJSON()` (campos extras como `expirationTime` são aceitos)."""

    endpoint: str = Field(min_length=1, max_length=2048, pattern=r"^https://")
    keys: ChavesPushIn
    expirationTime: float | None = None  # noqa: N815 - nome do contrato do navegador
