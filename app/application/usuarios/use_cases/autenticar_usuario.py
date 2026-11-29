from app.application.seguranca.ports import LoginThrottle, PasswordHasher, TokenService
from app.application.shared import telemetria
from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.dto import TokenPar
from app.application.usuarios.sessao import Relogio, agora_utc, emitir_par
from app.domain.exceptions import CredenciaisInvalidas


class AutenticarUsuario:
    def __init__(
        self,
        uow: UnitOfWork,
        hasher: PasswordHasher,
        tokens: TokenService,
        throttle: LoginThrottle,
        relogio: Relogio = agora_utc,
    ) -> None:
        self._uow = uow
        self._hasher = hasher
        self._tokens = tokens
        self._throttle = throttle
        self._relogio = relogio

    async def executar(self, email: str, senha: str, origem: str) -> TokenPar:
        email = email.lower()
        chave = f"{origem}:{email}"
        await self._throttle.verificar(chave)
        try:
            par = await self._autenticar(email, senha)
        except CredenciaisInvalidas:
            telemetria.contar("login_falha")
            await self._throttle.registrar_falha(chave)
            raise
        await self._throttle.zerar(chave)
        return par

    async def _autenticar(self, email: str, senha: str) -> TokenPar:
        usuario = await self._uow.usuarios.obter_por_email(email)
        if usuario is None:
            await self._hasher.verify_dummy()  # evita enumeração de usuários por tempo de resposta
            raise CredenciaisInvalidas
        if not usuario.ativo or not await self._hasher.verify(usuario.senha_hash, senha):
            raise CredenciaisInvalidas
        par = await emitir_par(self._uow, self._tokens, usuario, None, self._relogio())
        await self._uow.commit()
        return par
