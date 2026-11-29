from app.application.seguranca.ports import LoginThrottle, PasswordHasher, TokenService
from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.dto import TokenPar
from app.application.usuarios.sessao import Relogio, agora_utc, emitir_par
from app.application.usuarios.use_cases.encerrar_sessao import revogar_sessoes
from app.domain.exceptions import OperacaoNaoPermitida, SenhaAtualIncorreta
from app.domain.seguranca.refresh import MotivoRevogacao
from app.domain.usuarios.entities import Usuario


class AlterarPropriaSenha:
    def __init__(
        self,
        uow: UnitOfWork,
        hasher: PasswordHasher,
        throttle: LoginThrottle,
        tokens: TokenService,
        relogio: Relogio = agora_utc,
    ) -> None:
        self._uow = uow
        self._hasher = hasher
        self._throttle = throttle
        self._tokens = tokens
        self._relogio = relogio

    async def executar(self, ator: Usuario, senha_atual: str, nova_senha: str) -> TokenPar:
        """Troca a senha, revoga todas as sessões e devolve um par novo para a sessão atual."""
        # Mesmo limite do login: impede força bruta da senha atual com um token roubado.
        chave = f"alterar-senha:{ator.id_persistido}"
        await self._throttle.verificar(chave)
        if not await self._hasher.verify(ator.senha_hash, senha_atual):
            await self._throttle.registrar_falha(chave)
            raise SenhaAtualIncorreta
        await self._throttle.zerar(chave)
        if nova_senha == senha_atual:
            raise OperacaoNaoPermitida("senha_igual_a_atual")

        ator.senha_hash = await self._hasher.hash(nova_senha)
        await self._uow.usuarios.atualizar(ator)
        # Nunca gravar senha nem hash: só registra que o campo mudou.
        await self._uow.auditoria.registrar(
            ator.id_persistido,
            "alterar_senha",
            "usuario",
            str(ator.id_persistido),
            {"campos": ["senha"]},
        )
        await revogar_sessoes(
            self._uow,
            ator.id_persistido,
            MotivoRevogacao.SENHA_ALTERADA,
            ator.id_persistido,
            self._relogio,
        )
        par = await emitir_par(self._uow, self._tokens, ator, None, self._relogio())
        await self._uow.commit()
        return par
