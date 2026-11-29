"""Regras puras do refresh token com rotação e detecção de reuso."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class MotivoRevogacao(StrEnum):
    REUSO = "reuso"
    USUARIO_INATIVO = "usuario_inativo"
    SENHA_ALTERADA = "senha_alterada"
    SENHA_REDEFINIDA = "senha_redefinida"
    DESATIVADO = "desativado"
    PAPEL_ALTERADO = "papel_alterado"
    LOGOUT = "logout"
    LOGOUT_TODOS = "logout_todos"


class Decisao(StrEnum):
    VALIDO = "valido"
    REUSO = "reuso"  # já usado ou revogado: revoga a família inteira
    INVALIDO = "invalido"  # desconhecido ou expirado


@dataclass(frozen=True)
class RefreshRegistro:
    jti: str
    usuario_id: int
    familia_id: str
    expira_em: datetime
    usado_em: datetime | None = None
    revogado_em: datetime | None = None


def decidir_renovacao(registro: RefreshRegistro | None, agora: datetime) -> Decisao:
    """Decide o destino de um refresh já decodificado (assinatura e `exp` conferidos).

    A checagem de usuário ativo fica no caso de uso (precisa do repositório).
    """
    if registro is None:
        return Decisao.INVALIDO
    if registro.usado_em is not None or registro.revogado_em is not None:
        return Decisao.REUSO
    if registro.expira_em <= agora:
        return Decisao.INVALIDO
    return Decisao.VALIDO
