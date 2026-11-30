"""Exportação do dashboard em CSV e PDF: permissões, conteúdo, cabeçalhos e validações."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.dashboard.exportacao import TipoRelatorio
from app.domain.usuarios.entities import Papel
from tests.conftest import AuthHeaders
from tests.dashboard_helpers import ItemSemente, Massa, dias_atras, local

Headers = dict[str, str]
Factory = async_sessionmaker[AsyncSession]
RELATORIOS = [t.value for t in TipoRelatorio]


@pytest.fixture
async def massa(factory: Factory) -> Massa:
    return await Massa(factory).preparar()


@pytest.fixture
async def gerente(auth_headers: AuthHeaders) -> Headers:
    return await auth_headers("gerente@acai.com", Papel.GERENTE)


def _linhas(corpo: bytes) -> list[str]:
    assert corpo.startswith(b"\xef\xbb\xbf")  # BOM: o Excel abre em UTF-8
    return corpo.decode("utf-8-sig").splitlines()


@pytest.mark.parametrize("relatorio", RELATORIOS)
@pytest.mark.parametrize("formato", ["csv", "pdf"])
async def test_todo_relatorio_exporta_nos_dois_formatos(
    client: AsyncClient, gerente: Headers, relatorio: str, formato: str
) -> None:
    r = await client.get(
        f"/dashboard/exportar/{relatorio}", params={"formato": formato}, headers=gerente
    )
    assert r.status_code == 200, r.text
    assert f".{formato}" in r.headers["content-disposition"]
    assert r.headers["content-disposition"].startswith("attachment")
    if formato == "pdf":
        assert r.headers["content-type"] == "application/pdf"
        assert r.content.startswith(b"%PDF")
    else:
        assert r.headers["content-type"].startswith("text/csv")


@pytest.mark.parametrize("papel", [Papel.CAIXA, Papel.ATENDENTE])
async def test_caixa_e_atendente_nao_exportam(
    client: AsyncClient, auth_headers: AuthHeaders, papel: Papel
) -> None:
    h = await auth_headers(f"{papel}@acai.com", papel)
    r = await client.get("/dashboard/exportar/vendas", headers=h)
    assert r.status_code == 403 and r.json()["code"] == "permissao_negada"


async def test_sem_token_recebe_401(client: AsyncClient) -> None:
    assert (await client.get("/dashboard/exportar/vendas")).status_code == 401


async def test_relatorio_e_formato_desconhecidos_dao_422(
    client: AsyncClient, gerente: Headers
) -> None:
    assert (await client.get("/dashboard/exportar/xpto", headers=gerente)).status_code == 422
    r = await client.get("/dashboard/exportar/vendas", params={"formato": "xls"}, headers=gerente)
    assert r.status_code == 422


async def test_periodo_invalido_usa_a_mesma_validacao_do_dashboard(
    client: AsyncClient, gerente: Headers
) -> None:
    r = await client.get(
        "/dashboard/exportar/vendas",
        params={"de": dias_atras(0).isoformat(), "ate": dias_atras(5).isoformat()},
        headers=gerente,
    )
    assert r.status_code == 422


async def test_csv_de_vendas_traz_valores_em_formato_brasileiro(
    client: AsyncClient, gerente: Headers, massa: Massa
) -> None:
    dia = dias_atras(2)
    await massa.comanda(local(dia, 10), [ItemSemente(quantidade=2, preco="20.00")])
    await massa.comanda(local(dia, 11), [ItemSemente(quantidade=1, preco="30.50")])

    r = await client.get(
        "/dashboard/exportar/vendas",
        params={"de": dia.isoformat(), "ate": dia.isoformat()},
        headers=gerente,
    )
    assert r.status_code == 200
    linhas = _linhas(r.content)
    assert linhas[0] == "Vendas por dia"
    assert "Período" in linhas[1]
    assert f"{dia:%d/%m/%Y};{dia:%d/%m/%Y};2;70,50" in linhas
    assert linhas[-1] == "Total;;2;70,50"
    assert dia.isoformat() in r.headers["content-disposition"]


async def test_csv_de_mais_vendidos_neutraliza_formula_no_nome_do_produto(
    client: AsyncClient, gerente: Headers, massa: Massa
) -> None:
    dia = dias_atras(1)
    await massa.comanda(local(dia, 10), [ItemSemente(nome="=1+1", preco="10.00")])

    r = await client.get(
        "/dashboard/exportar/mais-vendidos",
        params={"de": dia.isoformat(), "ate": dia.isoformat()},
        headers=gerente,
    )
    linhas = _linhas(r.content)
    assert any(linha.startswith("'=1+1;1;10,00") for linha in linhas)
    assert not any(linha.startswith("=1+1") for linha in linhas)


async def test_pdf_aceita_nome_fora_do_latin1(
    client: AsyncClient, gerente: Headers, massa: Massa
) -> None:
    dia = dias_atras(1)
    await massa.comanda(local(dia, 10), [ItemSemente(nome="Açaí 🍇", preco="10.00")])

    r = await client.get(
        "/dashboard/exportar/mais-vendidos",
        params={"de": dia.isoformat(), "ate": dia.isoformat(), "formato": "pdf"},
        headers=gerente,
    )
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


async def test_fluxo_de_caixa_com_projecao_exporta_secao_extra(
    client: AsyncClient, gerente: Headers
) -> None:
    r = await client.get(
        "/dashboard/exportar/fluxo-caixa", params={"incluir_projecao": "true"}, headers=gerente
    )
    assert r.status_code == 200
    assert _linhas(r.content)[0] == "Fluxo de caixa"
