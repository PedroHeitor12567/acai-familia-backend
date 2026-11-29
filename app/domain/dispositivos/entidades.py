"""Celulares pareados por QR code para receber os avisos de pedidos fora do balcão.

O QR carrega só um código de uso único e curto; o celular o troca por um token próprio, que
só lê avisos e comandas abertas. Segredos (código e token) nunca são guardados em claro.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

TTL_CODIGO = timedelta(minutes=2)
NOME_PADRAO = "Celular"
MAX_NOME = 60


@dataclass(frozen=True)
class AssinaturaPush:
    """Assinatura Web Push do navegador do celular (`PushSubscription.toJSON()`)."""

    endpoint: str
    p256dh: str
    auth: str


@dataclass(frozen=True)
class Dispositivo:
    id: int
    usuario_id: int  # quem gerou o QR: o celular age com a permissão dele
    nome: str
    pareado_em: datetime
    ultimo_uso_em: datetime | None = None
    push_ativo: bool = False


def gerar_segredo() -> str:
    """Segredo opaco com 256 bits de entropia (por isso um hash simples basta)."""
    return secrets.token_urlsafe(32)


def hash_segredo(segredo: str) -> str:
    return hashlib.sha256(segredo.encode()).hexdigest()


def normalizar_nome(nome: str | None) -> str:
    limpo = " ".join((nome or "").split())[:MAX_NOME]
    return limpo or NOME_PADRAO
