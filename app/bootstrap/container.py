"""Composition root: único lugar que conhece as implementações concretas das portas.

Routers e casos de uso nunca importam `infrastructure`; recebem o que este módulo monta.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime
from functools import lru_cache
from typing import Annotated, TypeVar

from fastapi import Depends
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.bot.dto import ConfigBot
from app.application.bot.ports import (
    ConexaoWhatsapp,
    ContadorGemini,
    Interpretador,
    LimitadorMensagens,
    Mensageiro,
    Notificador,
    SegurancaWebhook,
)
from app.application.bot.use_cases.conexao import (
    DesconectarConexao,
    IniciarConexao,
    ObterConexao,
)
from app.application.bot.use_cases.consulta import ListarMensagens, ObterStatusBot
from app.application.bot.use_cases.processar_mensagem import ProcessarMensagem
from app.application.bot.use_cases.receber_mensagem import ReceberMensagens
from app.application.dashboard.ports import DashboardQueries
from app.application.seguranca.ports import LoginThrottle, PasswordHasher, TokenService
from app.application.unit_of_work import UnitOfWork
from app.application.usuarios.use_cases.alterar_propria_senha import AlterarPropriaSenha
from app.application.usuarios.use_cases.alterar_status_usuario import AlterarStatusUsuario
from app.application.usuarios.use_cases.atualizar_usuario import AtualizarUsuario
from app.application.usuarios.use_cases.autenticar_usuario import AutenticarUsuario
from app.application.usuarios.use_cases.criar_usuario import CriarUsuario
from app.application.usuarios.use_cases.listar_usuarios import ListarUsuarios
from app.application.usuarios.use_cases.obter_usuario import ObterUsuario
from app.application.usuarios.use_cases.redefinir_senha import RedefinirSenha
from app.application.usuarios.use_cases.renovar_token import RenovarToken
from app.config import Settings, get_settings
from app.domain.financeiro.regras import data_local
from app.infrastructure.bot_limites import ContadorGeminiDiario, LimitadorJanelaDeslizante
from app.infrastructure.gemini.cliente import GeminiInterpretador
from app.infrastructure.notificacoes import Broadcaster, fluxo_sse
from app.infrastructure.persistence.dashboard_queries import SqlAlchemyDashboardQueries
from app.infrastructure.persistence.session import get_session, get_session_factory
from app.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWork
from app.infrastructure.security.hashing import Argon2Hasher
from app.infrastructure.security.jwt_service import JwtService
from app.infrastructure.security.rate_limit import InMemoryLoginThrottle
from app.infrastructure.whatsapp.assinatura import SegurancaWebhookEvolution, SegurancaWebhookMeta
from app.infrastructure.whatsapp.cloud_api import CloudApiMensageiro
from app.infrastructure.whatsapp.evolution import EvolutionGateway, extrair_mensagens_evolution
from app.infrastructure.whatsapp.payload import extrair_mensagens

# --- singletons ----------------------------------------------------------------------------


@lru_cache
def get_hasher() -> PasswordHasher:
    return Argon2Hasher()


@lru_cache
def get_login_throttle() -> InMemoryLoginThrottle:
    s = get_settings()
    return InMemoryLoginThrottle(s.login_max_attempts, s.login_lockout_seconds)


@lru_cache
def get_broadcaster() -> Broadcaster:
    return Broadcaster()


@lru_cache
def get_limitador_bot() -> LimitadorJanelaDeslizante:
    s = get_settings()
    return LimitadorJanelaDeslizante(s.bot_rate_limit_msgs, s.bot_rate_limit_janela_s)


@lru_cache
def get_contador_gemini() -> ContadorGeminiDiario:
    return ContadorGeminiDiario(get_settings().bot_gemini_max_dia)


# --- construtores puros (usáveis fora do FastAPI: scripts, workers, testes) -----------------


def build_uow(session: AsyncSession) -> UnitOfWork:
    return SqlAlchemyUnitOfWork(session)


def build_dashboard_queries(session: AsyncSession, fuso: str) -> DashboardQueries:
    return SqlAlchemyDashboardQueries(session, fuso)


def build_token_service(settings: Settings) -> TokenService:
    return JwtService(settings)


def build_criar_usuario(session: AsyncSession) -> CriarUsuario:
    return CriarUsuario(build_uow(session), get_hasher())


def abrir_sessao() -> AsyncSession:
    return get_session_factory()()


# --- providers do FastAPI -------------------------------------------------------------------


async def get_db() -> AsyncIterator[AsyncSession]:
    async for session in get_session():
        yield session


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[AsyncSession, Depends(get_db)]


def get_uow(session: SessionDep) -> UnitOfWork:
    return build_uow(session)


def get_token_service(settings: SettingsDep) -> TokenService:
    return build_token_service(settings)


def get_throttle() -> LoginThrottle:
    return get_login_throttle()


def get_hoje(settings: SettingsDep) -> date:
    return data_local(datetime.now(UTC), settings.timezone)


def get_dashboard_queries(session: SessionDep, settings: SettingsDep) -> DashboardQueries:
    """Consultas de leitura do dashboard: a mesma sessão da requisição, sem UoW de escrita."""
    return build_dashboard_queries(session, settings.timezone)


def _segredo(valor: SecretStr | None) -> str:
    return valor.get_secret_value() if valor else ""


def get_seguranca_webhook(settings: SettingsDep) -> SegurancaWebhook:
    return SegurancaWebhookMeta(
        _segredo(settings.whatsapp_app_secret), _segredo(settings.whatsapp_verify_token)
    )


def _gateway_evolution(settings: Settings) -> EvolutionGateway:
    return EvolutionGateway(
        settings.evolution_api_url or "",
        _segredo(settings.evolution_api_key),
        settings.evolution_instance,
        settings.evolution_webhook_url or "",
        _segredo(settings.evolution_webhook_secret),
        settings.gemini_timeout_s,
    )


def get_seguranca_evolution(settings: SettingsDep) -> SegurancaWebhook:
    return SegurancaWebhookEvolution(_segredo(settings.evolution_webhook_secret))


def get_conexao(settings: SettingsDep) -> ConexaoWhatsapp | None:
    """Conexão por QR code: só existe com `WHATSAPP_PROVIDER=evolution`."""
    return _gateway_evolution(settings) if settings.whatsapp_provider == "evolution" else None


def get_mensageiro(settings: SettingsDep) -> Mensageiro:
    if settings.whatsapp_provider == "evolution":
        return _gateway_evolution(settings)
    return CloudApiMensageiro(
        _segredo(settings.whatsapp_access_token),
        settings.whatsapp_phone_number_id or "",
        settings.whatsapp_graph_version,
    )


def get_interpretador(settings: SettingsDep) -> Interpretador:
    return GeminiInterpretador(
        _segredo(settings.gemini_api_key), settings.gemini_model, settings.gemini_timeout_s
    )


FluxoEventos = Callable[[], AsyncIterator[str]]


def get_fluxo_eventos() -> FluxoEventos:
    """Corpo `text/event-stream` dos avisos ao atendente (o router não conhece o broadcaster)."""
    return lambda: fluxo_sse(get_broadcaster())


def get_notificador() -> Notificador:
    return get_broadcaster()


def get_limitador() -> LimitadorMensagens:
    return get_limitador_bot()


def get_contador() -> ContadorGemini:
    return get_contador_gemini()


def get_bot_session_factory() -> async_sessionmaker[AsyncSession]:
    """Fábrica de sessões do processamento em segundo plano (fora do ciclo da requisição)."""
    return get_session_factory()


def config_bot(settings: Settings) -> ConfigBot:
    return ConfigBot(
        ativo=settings.bot_ativo,
        rascunho_ttl_min=settings.bot_rascunho_ttl_min,
        handoff_ttl_min=settings.bot_handoff_ttl_min,
        max_itens=settings.bot_max_itens,
        max_comandas_abertas=settings.bot_max_comandas_abertas,
    )


UowDep = Annotated[UnitOfWork, Depends(get_uow)]
DashboardQueriesDep = Annotated[DashboardQueries, Depends(get_dashboard_queries)]
TokensDep = Annotated[TokenService, Depends(get_token_service)]

_Caso = TypeVar("_Caso")


def caso_de_uso(caso: Callable[[UnitOfWork], _Caso]) -> Callable[[UowDep], _Caso]:
    """Provider FastAPI de um caso de uso que só depende da UoW (cardápio e estoque)."""

    def provider(uow: UowDep) -> _Caso:
        return caso(uow)

    return provider


def consulta_de_uso(
    caso: Callable[[DashboardQueries], _Caso],
) -> Callable[[DashboardQueriesDep], _Caso]:
    """Provider FastAPI de um caso de uso de leitura do dashboard."""

    def provider(queries: DashboardQueriesDep) -> _Caso:
        return caso(queries)

    return provider


ProcessadorBot = Callable[[str], Awaitable[None]]


def get_processador_bot(
    settings: SettingsDep,
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_bot_session_factory)],
    mensageiro: Annotated[Mensageiro, Depends(get_mensageiro)],
    interpretador: Annotated[Interpretador, Depends(get_interpretador)],
    notificador: Annotated[Notificador, Depends(get_notificador)],
    limitador: Annotated[LimitadorMensagens, Depends(get_limitador)],
    contador: Annotated[ContadorGemini, Depends(get_contador)],
) -> ProcessadorBot:
    """Devolve a tarefa que roda **depois** do 200: abre sessão e UoW próprios, nunca reaproveita
    a sessão da requisição (que já terá terminado)."""
    config = config_bot(settings)

    async def processar(message_id: str) -> None:
        async with factory() as session:
            caso = ProcessarMensagem(
                build_uow(session),
                mensageiro,
                interpretador,
                notificador,
                limitador,
                contador,
                config,
            )
            await caso.executar(message_id)

    return processar


def _numeros_permitidos(settings: Settings) -> frozenset[str]:
    return frozenset("".join(c for c in n if c.isdigit()) for n in settings.bot_numeros_permitidos)


def get_receber_mensagens(uow: UowDep, settings: SettingsDep) -> ReceberMensagens:
    return ReceberMensagens(
        uow, extrair_mensagens, settings.bot_ativo, permitidos=_numeros_permitidos(settings)
    )


def get_receber_mensagens_evolution(uow: UowDep, settings: SettingsDep) -> ReceberMensagens:
    # O webhook do Evolution só vale quando ele é o provedor configurado.
    ativo = settings.bot_ativo and settings.whatsapp_provider == "evolution"
    return ReceberMensagens(
        uow, extrair_mensagens_evolution, ativo, permitidos=_numeros_permitidos(settings)
    )


def get_obter_conexao(
    conexao: Annotated[ConexaoWhatsapp | None, Depends(get_conexao)],
) -> ObterConexao:
    return ObterConexao(conexao)


def get_iniciar_conexao(
    uow: UowDep, conexao: Annotated[ConexaoWhatsapp | None, Depends(get_conexao)]
) -> IniciarConexao:
    return IniciarConexao(uow, conexao)


def get_desconectar_conexao(
    uow: UowDep, conexao: Annotated[ConexaoWhatsapp | None, Depends(get_conexao)]
) -> DesconectarConexao:
    return DesconectarConexao(uow, conexao)


def get_listar_mensagens(uow: UowDep) -> ListarMensagens:
    return ListarMensagens(uow)


def get_status_bot(
    uow: UowDep, settings: SettingsDep, contador: Annotated[ContadorGemini, Depends(get_contador)]
) -> ObterStatusBot:
    return ObterStatusBot(uow, contador, settings.bot_ativo)


def get_autenticar_usuario(
    uow: UowDep, tokens: TokensDep, throttle: Annotated[LoginThrottle, Depends(get_throttle)]
) -> AutenticarUsuario:
    return AutenticarUsuario(uow, get_hasher(), tokens, throttle)


def get_renovar_token(uow: UowDep, tokens: TokensDep) -> RenovarToken:
    return RenovarToken(uow, tokens)


def get_criar_usuario(uow: UowDep) -> CriarUsuario:
    return CriarUsuario(uow, get_hasher())


def get_listar_usuarios(uow: UowDep) -> ListarUsuarios:
    return ListarUsuarios(uow)


def get_obter_usuario(uow: UowDep) -> ObterUsuario:
    return ObterUsuario(uow)


def get_atualizar_usuario(uow: UowDep) -> AtualizarUsuario:
    return AtualizarUsuario(uow)


def get_alterar_status_usuario(uow: UowDep) -> AlterarStatusUsuario:
    return AlterarStatusUsuario(uow)


def get_alterar_propria_senha(
    uow: UowDep, throttle: Annotated[LoginThrottle, Depends(get_throttle)]
) -> AlterarPropriaSenha:
    return AlterarPropriaSenha(uow, get_hasher(), throttle)


def get_redefinir_senha(uow: UowDep) -> RedefinirSenha:
    return RedefinirSenha(uow, get_hasher())
