import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bootstrap.container import build_token_service
from app.config import get_settings
from app.domain.usuarios.entities import Papel
from app.infrastructure.persistence.auditoria.models import AuditLogModel
from app.infrastructure.persistence.seguranca.models import RefreshTokenModel
from tests.conftest import SENHA, CriarUsuarioFn

NOVA = "outra-senha-forte-9"


async def _login(client: AsyncClient, email: str) -> dict[str, str]:
    r = await client.post("/auth/login", json={"email": email, "senha": SENHA})
    assert r.status_code == 200, r.text
    return dict(r.json())


async def _refresh(client: AsyncClient, token: str) -> tuple[int, dict[str, str]]:
    r = await client.post("/auth/refresh", json={"refresh_token": token})
    return r.status_code, dict(r.json())


def _bearer(par: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {par['access_token']}"}


@pytest.fixture
async def admin(criar_usuario: CriarUsuarioFn) -> str:
    await criar_usuario("admin@acai.com", Papel.ADMIN)
    return "admin@acai.com"


async def test_login_grava_refresh_e_refresh_rotaciona(
    client: AsyncClient, admin: str, factory: async_sessionmaker[AsyncSession]
) -> None:
    par = await _login(client, admin)
    async with factory() as s:
        assert len(list(await s.scalars(select(RefreshTokenModel)))) == 1
    status, novo = await _refresh(client, par["refresh_token"])
    assert status == 200 and novo["refresh_token"] != par["refresh_token"]
    async with factory() as s:
        linhas = list(await s.scalars(select(RefreshTokenModel)))
    assert len(linhas) == 2 and len({m.familia_id for m in linhas}) == 1
    assert sum(m.usado_em is not None for m in linhas) == 1


async def test_reuso_revoga_a_familia_inteira_e_audita(
    client: AsyncClient, admin: str, factory: async_sessionmaker[AsyncSession]
) -> None:
    par = await _login(client, admin)
    _, novo = await _refresh(client, par["refresh_token"])
    status, corpo = await _refresh(client, par["refresh_token"])  # reuso do antigo
    assert status == 401 and corpo["code"] == "token_invalido"
    status, _ = await _refresh(client, novo["refresh_token"])  # o novo também caiu
    assert status == 401
    async with factory() as s:
        logs = list(await s.scalars(select(AuditLogModel)))
        motivos = {m.motivo_revogacao for m in await s.scalars(select(RefreshTokenModel))}
    reusos = [a for a in logs if a.acao == "reuso_refresh_detectado"]
    assert len(reusos) == 2  # o reuso do antigo e a tentativa com o novo, já revogado
    assert all(set(a.detalhes or {}) == {"familia_id"} for a in reusos)
    assert motivos == {"reuso"}


async def test_todos_os_motivos_de_falha_dao_a_mesma_resposta(
    client: AsyncClient, admin: str
) -> None:
    par = await _login(client, admin)
    pre_deploy = build_token_service(get_settings()).criar_refresh(1)  # sem linha na tabela
    await _refresh(client, par["refresh_token"])  # consome o original
    respostas = [
        await client.post("/auth/refresh", json={"refresh_token": t})
        for t in (pre_deploy, "lixo", par["access_token"])
    ]
    assert {(r.status_code, r.text) for r in respostas} == {(401, respostas[0].text)}


async def test_logout_e_idempotente(client: AsyncClient, admin: str) -> None:
    par = await _login(client, admin)
    for _ in range(2):
        r = await client.post("/auth/logout", json={"refresh_token": par["refresh_token"]})
        assert r.status_code == 204
    assert (await client.post("/auth/logout", json={"refresh_token": "lixo"})).status_code == 204
    assert (await _refresh(client, par["refresh_token"]))[0] == 401


async def test_logout_todos_revoga_todas_as_sessoes(client: AsyncClient, admin: str) -> None:
    a, b = await _login(client, admin), await _login(client, admin)
    assert (await client.post("/auth/logout-todos", headers=_bearer(a))).status_code == 204
    assert (await _refresh(client, a["refresh_token"]))[0] == 401
    assert (await _refresh(client, b["refresh_token"]))[0] == 401
    assert (await client.post("/auth/logout-todos")).status_code == 401


async def test_alterar_senha_revoga_antigos_e_mantem_a_sessao_atual(
    client: AsyncClient, admin: str
) -> None:
    antigo = await _login(client, admin)
    r = await client.post(
        "/auth/alterar-senha",
        json={"senha_atual": SENHA, "nova_senha": NOVA},
        headers=_bearer(antigo),
    )
    assert r.status_code == 200
    atual = r.json()
    assert (await _refresh(client, antigo["refresh_token"]))[0] == 401
    assert (await _refresh(client, atual["refresh_token"]))[0] == 200


@pytest.mark.parametrize(
    ("metodo", "sufixo", "corpo"),
    [
        ("post", "/redefinir-senha", {"nova_senha": NOVA}),
        ("post", "/desativar", {}),
        ("patch", "", {"papel": "gerente"}),
    ],
)
async def test_acoes_do_admin_revogam_as_sessoes_do_alvo(
    client: AsyncClient,
    admin: str,
    criar_usuario: CriarUsuarioFn,
    metodo: str,
    sufixo: str,
    corpo: dict[str, str],
) -> None:
    h = _bearer(await _login(client, admin))
    await criar_usuario("alvo@acai.com", Papel.CAIXA)
    par = await _login(client, "alvo@acai.com")
    alvo = (await client.get("/auth/me", headers=_bearer(par))).json()["id"]
    r = await client.request(metodo, f"/usuarios/{alvo}{sufixo}", json=corpo, headers=h)
    assert r.status_code in (200, 204), r.text
    assert (await _refresh(client, par["refresh_token"]))[0] == 401


async def test_rate_limit_do_refresh(client: AsyncClient) -> None:
    codigos = {
        (await client.post("/auth/refresh", json={"refresh_token": "x"})).status_code
        for _ in range(31)
    }
    assert codigos == {401, 429}
