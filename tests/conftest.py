import os

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["SECRET_KEY"] = "chave-de-teste-com-mais-de-trinta-e-dois-caracteres"
os.environ["ENVIRONMENT"] = "test"

from collections.abc import AsyncIterator, Awaitable, Callable  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from httpx import ASGITransport, AsyncClient, Response  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.application.bot.use_cases.worker import ReivindicarEProcessar  # noqa: E402
from app.bootstrap.container import (  # noqa: E402
    build_processar_mensagem,
    build_uow_factory,
    get_bot_session_factory,
    get_contador,
    get_db,
    get_hasher,
    get_interpretador,
    get_limitador,
    get_login_throttle,
    get_mensageiro,
    get_notificador,
    get_refresh_throttle_singleton,
)
from app.config import Settings, get_settings  # noqa: E402
from app.domain.usuarios.entities import Papel, Usuario  # noqa: E402
from app.infrastructure.bot_limites import (  # noqa: E402
    ContadorGeminiDiario,
    LimitadorJanelaDeslizante,
)
from app.infrastructure.persistence.registry import Base  # noqa: E402
from app.infrastructure.persistence.usuarios.repository import (  # noqa: E402
    SqlAlchemyUsuarioRepository,
)
from app.main import create_app  # noqa: E402
from tests.bot_helpers import (  # noqa: E402
    SEGREDO_APP,
    VERIFY_TOKEN,
    FakeInterpretador,
    FakeMensageiro,
    FakeNotificador,
    assinar,
    corpo_json,
    so_intencao,
)
from tests.comandas_helpers import Semente, semear_cardapio  # noqa: E402

SENHA = "senha-forte-123"

# (email, papel) -> cria o usuário com a senha `SENHA`; ver a fixture `criar_usuario`.
CriarUsuarioFn = Callable[[str, Papel], Awaitable[None]]
# (email, papel) -> {"Authorization": "Bearer ..."}; ver a fixture `auth_headers`.
AuthHeaders = Callable[[str, Papel], Awaitable[dict[str, str]]]


@pytest.fixture
async def factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    # SQLite só nos testes unitários/de API; produção e migrations usam PostgreSQL.
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(bind=engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def client(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    app = create_app()

    async def _db() -> AsyncIterator[AsyncSession]:
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    get_login_throttle().zerar_tudo()
    get_refresh_throttle_singleton().zerar_tudo()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def criar_usuario(factory: async_sessionmaker[AsyncSession]) -> CriarUsuarioFn:
    async def _criar(email: str, papel: Papel) -> None:
        async with factory() as s:
            await SqlAlchemyUsuarioRepository(s).adicionar(
                Usuario(
                    nome="Teste",
                    email=email,
                    senha_hash=await get_hasher().hash(SENHA),
                    papel=papel,
                )
            )
            await s.commit()

    return _criar


@pytest.fixture
def auth_headers(client: AsyncClient, criar_usuario: CriarUsuarioFn) -> AuthHeaders:
    """Cria o usuário (senha `SENHA`), faz login e devolve o header `Authorization`."""

    async def _headers(email: str, papel: Papel) -> dict[str, str]:
        await criar_usuario(email, papel)
        r = await client.post("/auth/login", json={"email": email, "senha": SENHA})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _headers


@pytest.fixture
async def pg_session() -> AsyncIterator[AsyncSession]:
    """Sessão em PostgreSQL real (schema já migrado pelo Alembic), isolada por rollback."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL não definida")
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            trans = await conn.begin()
            # create_savepoint: commits feitos pelo código testado viram savepoints e o
            # rollback final da transação externa desfaz tudo.
            session = AsyncSession(
                bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
            )
            try:
                yield session
            finally:
                await session.close()
                await trans.rollback()
    finally:
        await engine.dispose()


@pytest.fixture
async def pg_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL não definida")
    engine = create_async_engine(url, pool_size=20)
    try:
        yield async_sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture
async def pg_client(pg_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    """API completa sobre o PostgreSQL migrado pelo Alembic (sem `create_all`).

    Todas as requisições usam a `pg_session`, então o que o teste grava some no rollback final.
    """
    app = create_app()

    async def _db() -> AsyncIterator[AsyncSession]:
        yield pg_session

    app.dependency_overrides[get_db] = _db
    get_login_throttle().zerar_tudo()
    get_refresh_throttle_singleton().zerar_tudo()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# --- bot do WhatsApp: API completa com fakes de WhatsApp e Gemini (sem rede) -------------------


@dataclass
class BotCtx:
    client: AsyncClient
    app: FastAPI
    factory: async_sessionmaker[AsyncSession]
    mensageiro: FakeMensageiro
    notificador: FakeNotificador
    interpretador: FakeInterpretador
    sem: Semente
    settings: Settings
    limitador: LimitadorJanelaDeslizante
    contador: ContadorGeminiDiario
    ativo: bool = True
    repetir_falhas: bool = False

    async def processar(self) -> int:
        """Roda o worker até a fila esvaziar (o webhook só grava `recebida`)."""
        passo = ReivindicarEProcessar(
            build_uow_factory(self.factory),
            lambda uow: build_processar_mensagem(
                uow,
                self.settings,
                self.mensageiro,
                self.interpretador,
                self.notificador,
                self.limitador,
                self.contador,
                repetir_falhas=self.repetir_falhas,
            ),
        )
        total = 0
        while await passo.executar():
            total += 1
        return total

    async def post(
        self,
        payload: dict[str, Any],
        *,
        assinatura: str | None | bool = True,
        processar: bool = True,
    ) -> Response:
        corpo = corpo_json(payload)
        headers = {"Content-Type": "application/json"}
        if assinatura is True:
            headers["X-Hub-Signature-256"] = assinar(corpo)
        elif isinstance(assinatura, str):
            headers["X-Hub-Signature-256"] = assinatura
        resposta = await self.client.post("/webhooks/whatsapp", content=corpo, headers=headers)
        if processar:
            await self.processar()
        return resposta


@pytest.fixture
async def bot_ctx(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[BotCtx]:
    async with factory() as s:
        sem = await semear_cardapio(s)
    app = create_app()
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url="sqlite+aiosqlite:///:memory:",
        secret_key=os.environ["SECRET_KEY"],
        environment="test",
        bot_ativo=True,
        whatsapp_verify_token=VERIFY_TOKEN,
        whatsapp_app_secret=SEGREDO_APP,
        whatsapp_access_token="acesso-de-teste",
        whatsapp_phone_number_id="123",
        gemini_api_key="chave-de-teste",
    )
    limitador = LimitadorJanelaDeslizante(settings.bot_rate_limit_msgs, 600)
    contador = ContadorGeminiDiario(settings.bot_gemini_max_dia)
    ctx = BotCtx(
        client=None,  # type: ignore[arg-type]
        app=app,
        factory=factory,
        mensageiro=FakeMensageiro(),
        notificador=FakeNotificador(),
        interpretador=FakeInterpretador(so_intencao("outro")),
        sem=sem,
        settings=settings,
        limitador=limitador,
        contador=contador,
    )

    async def _db() -> AsyncIterator[AsyncSession]:
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_bot_session_factory] = lambda: factory
    app.dependency_overrides[get_mensageiro] = lambda: ctx.mensageiro
    app.dependency_overrides[get_interpretador] = lambda: ctx.interpretador
    app.dependency_overrides[get_notificador] = lambda: ctx.notificador
    app.dependency_overrides[get_limitador] = lambda: limitador
    app.dependency_overrides[get_contador] = lambda: contador
    get_login_throttle().zerar_tudo()
    get_refresh_throttle_singleton().zerar_tudo()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        ctx.client = c
        yield ctx
