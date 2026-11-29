from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.domain.seguranca.refresh import MotivoRevogacao, RefreshRegistro
from app.domain.usuarios.entities import Papel


@dataclass(frozen=True)
class TokenClaims:
    usuario_id: int
    tipo: str
    papel: Papel | None = None
    jti: str | None = None


@dataclass(frozen=True)
class RefreshEmitido:
    token: str
    jti: str
    expira_em: datetime


class PasswordHasher(Protocol):
    async def hash(self, senha: str) -> str: ...
    async def verify(self, senha_hash: str, senha: str) -> bool: ...
    async def verify_dummy(self) -> None: ...


class TokenService(Protocol):
    def criar_access(self, usuario_id: int, papel: Papel) -> str: ...
    def criar_refresh(self, usuario_id: int) -> str: ...
    def emitir_refresh(self, usuario_id: int) -> RefreshEmitido:
        """Como `criar_refresh`, mas devolve também o `jti` e a expiração a gravar."""
        ...

    def decodificar(self, token: str, tipo: str) -> TokenClaims:
        """Levanta `TokenInvalido` se o token for inválido, expirado ou de outro tipo."""
        ...


class RefreshTokenRepository(Protocol):
    async def adicionar(
        self,
        jti: str,
        usuario_id: int,
        familia_id: str,
        emitido_em: datetime,
        expira_em: datetime,
    ) -> None: ...

    async def obter_para_atualizar(self, jti: str) -> RefreshRegistro | None:
        """Lê a linha com `SELECT ... FOR UPDATE` (serializa refresh simultâneos)."""
        ...

    async def marcar_usado(self, jti: str, quando: datetime) -> None: ...

    async def revogar_familia(
        self, familia_id: str, motivo: MotivoRevogacao, quando: datetime
    ) -> int: ...

    async def revogar_do_usuario(
        self, usuario_id: int, motivo: MotivoRevogacao, quando: datetime
    ) -> int:
        """Revoga todas as famílias do usuário; devolve quantas tinham sessão viva."""
        ...

    async def remover_vencidos(self, antes: datetime) -> int: ...


class LoginThrottle(Protocol):
    async def verificar(self, chave: str) -> None:
        """Levanta `MuitasTentativas` se a chave estiver bloqueada."""
        ...

    async def registrar_falha(self, chave: str) -> None: ...
    async def zerar(self, chave: str) -> None: ...
