"""Login por QR (Evolution) pela API completa: webhook, filtros e rotas de conexão."""

from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.application.bot.ports import EstadoConexao
from app.bootstrap.container import get_conexao
from app.config import Settings, get_settings
from app.domain.exceptions import GatewayIndisponivel
from app.domain.usuarios.entities import Papel
from app.infrastructure.persistence.auditoria.models import AuditLogModel
from app.infrastructure.persistence.bot.models import WhatsappMensagemModel
from tests.bot_helpers import WA_ID, corpo_json, pedido, so_intencao
from tests.conftest import AuthHeaders, BotCtx

SEGREDO = "segredo-do-webhook-evolution"
URL = "/webhooks/whatsapp/evolution"


class FakeConexao:
    def __init__(self) -> None:
        self.status = "desconectado"
        self.chamadas: list[str] = []
        self.falhar = False

    async def iniciar(self) -> EstadoConexao:
        self.chamadas.append("iniciar")
        if self.falhar:
            raise GatewayIndisponivel("ConnectError")
        self.status = "aguardando_qr"
        return EstadoConexao("aguardando_qr", "data:image/png;base64,QR")

    async def estado(self) -> EstadoConexao:
        return EstadoConexao(
            self.status, None, "+55 •• •••••-1234" if self.status == "conectado" else None
        )  # type: ignore[arg-type]

    async def desconectar(self) -> None:
        self.chamadas.append("desconectar")
        self.status = "desconectado"


@pytest.fixture
def evo(bot_ctx: BotCtx) -> BotCtx:
    """A mesma API do bot, agora com o Evolution como provedor."""
    base: Settings = bot_ctx.app.dependency_overrides[get_settings]()
    settings = base.model_copy(
        update={
            "whatsapp_provider": "evolution",
            "evolution_webhook_secret": SecretStr(SEGREDO),
            "evolution_api_key": SecretStr("k"),
            "evolution_api_url": "http://evolution:8080",
            "evolution_webhook_url": "http://api/webhooks/whatsapp/evolution",
        }
    )
    bot_ctx.app.dependency_overrides[get_settings] = lambda: settings
    conexao = FakeConexao()
    bot_ctx.app.dependency_overrides[get_conexao] = lambda: conexao
    bot_ctx.conexao = conexao  # type: ignore[attr-defined]
    return bot_ctx


def _evento(
    texto: str = "oi", *, id: str = "3EB1", numero: str = WA_ID, **chave: Any
) -> dict[str, Any]:
    return {
        "event": "messages.upsert",
        "instance": "acai",
        "data": {
            "key": {"remoteJid": f"{numero}@s.whatsapp.net", "fromMe": False, "id": id, **chave},
            "pushName": "Maria",
            "message": {"conversation": texto},
            "messageType": "conversation",
        },
    }


async def _post(ctx: BotCtx, payload: dict[str, Any], segredo: str | None = SEGREDO) -> Any:
    headers = {"Content-Type": "application/json"}
    if segredo is not None:
        headers["x-webhook-secret"] = segredo
    resposta = await ctx.client.post(URL, content=corpo_json(payload), headers=headers)
    await ctx.processar()
    return resposta


async def _registros(ctx: BotCtx) -> int:
    async with ctx.factory() as s:
        return len((await s.scalars(select(WhatsappMensagemModel))).all())


# --- webhook ------------------------------------------------------------------------------


@pytest.mark.parametrize("segredo", [None, "", "errado"])
async def test_webhook_sem_o_segredo_certo_e_403_e_nada_e_gravado(
    evo: BotCtx, segredo: str | None
) -> None:
    r = await _post(evo, _evento("texto-secreto"), segredo)
    assert r.status_code == 403 and r.json()["code"] == "assinatura_invalida"
    assert await _registros(evo) == 0 and evo.mensageiro.enviadas == []


async def test_mensagem_do_cliente_e_processada_e_respondida(evo: BotCtx) -> None:
    r = await _post(evo, _evento("oi"))
    assert r.status_code == 200
    assert await _registros(evo) == 1 and len(evo.mensageiro.enviadas) == 1
    assert evo.mensageiro.enviadas[0][0] == WA_ID


async def test_mensagem_reentregue_so_vale_uma_vez(evo: BotCtx) -> None:
    for _ in range(3):
        assert (await _post(evo, _evento("oi", id="dup"))).status_code == 200
    assert await _registros(evo) == 1 and len(evo.mensageiro.enviadas) == 1


@pytest.mark.parametrize(
    "payload",
    [
        _evento(fromMe=True),  # o que o próprio dono digitou
        {
            **_evento(),
            "data": {
                **_evento()["data"],
                "key": {"remoteJid": "1203@g.us", "fromMe": False, "id": "g"},
            },
        },
        {"event": "connection.update", "data": {"state": "open"}},
    ],
)
async def test_grupo_mensagem_propria_e_eventos_de_conexao_sao_ignorados(
    evo: BotCtx, payload: dict[str, Any]
) -> None:
    r = await _post(evo, payload)
    assert r.status_code == 200 and await _registros(evo) == 0 and evo.mensageiro.enviadas == []


async def test_so_numeros_permitidos_falam_com_o_bot(evo: BotCtx) -> None:
    atual: Settings = evo.app.dependency_overrides[get_settings]()
    evo.app.dependency_overrides[get_settings] = lambda: atual.model_copy(
        update={"bot_numeros_permitidos": ["+55 (11) 98765-1234"]}
    )
    await _post(evo, _evento("oi", id="a", numero="5521900001111"))  # fora da lista
    assert await _registros(evo) == 0 and evo.mensageiro.enviadas == []
    await _post(evo, _evento("oi", id="b", numero=WA_ID))  # dentro da lista (formatado diferente)
    assert await _registros(evo) == 1


async def test_o_webhook_evolution_nao_processa_quando_o_provedor_e_a_meta(bot_ctx: BotCtx) -> None:
    # bot_ctx usa o provedor "cloud": o endpoint existe mas o segredo não está configurado.
    r = await _post(bot_ctx, _evento("oi"), SEGREDO)
    assert r.status_code == 403 and await _registros(bot_ctx) == 0


async def test_fluxo_completo_de_pedido_pelo_evolution(evo: BotCtx) -> None:
    sem = evo.sem
    evo.interpretador.fila = [pedido(sem.produto_id, sem.tamanho_id), so_intencao("confirmar")]
    await _post(evo, _evento("quero um açaí", id="1"))
    assert "Total: R$ 18,90" in evo.mensageiro.textos[-1]
    await _post(evo, _evento("sim", id="2"))
    assert "Pedido confirmado" in evo.mensageiro.textos[-1]
    assert evo.notificador.tipos == ["pedido_whatsapp"]


# --- rotas de conexão ---------------------------------------------------------------------


async def test_gestor_conecta_ve_o_qr_e_desconecta(evo: BotCtx, auth_headers: AuthHeaders) -> None:
    headers = await auth_headers("g@acai.com", Papel.GERENTE)
    r = await evo.client.get("/bot/conexao", headers=headers)
    assert r.json() == {"status": "desconectado", "qrcode": None, "numero": None}

    r = await evo.client.post("/bot/conexao", headers=headers)
    assert r.status_code == 200
    assert r.json() == {
        "status": "aguardando_qr",
        "qrcode": "data:image/png;base64,QR",
        "numero": None,
    }

    evo.conexao.status = "conectado"  # type: ignore[attr-defined]
    r = await evo.client.get("/bot/conexao", headers=headers)
    assert r.json()["status"] == "conectado" and r.json()["numero"] == "+55 •• •••••-1234"

    assert (await evo.client.delete("/bot/conexao", headers=headers)).status_code == 204
    assert evo.conexao.chamadas == ["iniciar", "desconectar"]  # type: ignore[attr-defined]
    async with evo.factory() as s:
        acoes = (
            await s.scalars(select(AuditLogModel.acao).where(AuditLogModel.entidade == "bot"))
        ).all()
    assert list(acoes) == ["desconectar_whatsapp"]


@pytest.mark.parametrize("papel", [Papel.CAIXA, Papel.ATENDENTE])
async def test_caixa_e_atendente_nao_conectam_o_whatsapp(
    evo: BotCtx, auth_headers: AuthHeaders, papel: Papel
) -> None:
    headers = await auth_headers(f"{papel}@acai.com", papel)
    assert (await evo.client.get("/bot/conexao", headers=headers)).status_code == 403
    assert (await evo.client.post("/bot/conexao", headers=headers)).status_code == 403
    assert (await evo.client.delete("/bot/conexao", headers=headers)).status_code == 403
    assert evo.conexao.chamadas == []  # type: ignore[attr-defined]


async def test_conexao_sem_token_e_401(evo: BotCtx) -> None:
    for metodo in ("get", "post", "delete"):
        assert (await getattr(evo.client, metodo)("/bot/conexao")).status_code == 401


async def test_gateway_fora_do_ar_e_502(evo: BotCtx, auth_headers: AuthHeaders) -> None:
    headers = await auth_headers("g@acai.com", Papel.GERENTE)
    evo.conexao.falhar = True  # type: ignore[attr-defined]
    r = await evo.client.post("/bot/conexao", headers=headers)
    assert r.status_code == 502 and r.json()["code"] == "gateway_indisponivel"


async def test_provedor_oficial_nao_tem_conexao_por_qr(
    bot_ctx: BotCtx, auth_headers: AuthHeaders
) -> None:
    headers = await auth_headers("g@acai.com", Papel.GERENTE)
    r = await bot_ctx.client.post("/bot/conexao", headers=headers)
    assert r.status_code == 409 and r.json()["code"] == "conexao_nao_suportada"
