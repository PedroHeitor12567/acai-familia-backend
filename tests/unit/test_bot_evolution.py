"""Adaptador do Evolution API (login por QR): servidor simulado com `httpx.MockTransport`."""

import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.domain.bot.erros import EnvioFalhou
from app.domain.exceptions import GatewayIndisponivel
from app.infrastructure.whatsapp.assinatura import SegurancaWebhookEvolution
from app.infrastructure.whatsapp.evolution import (
    CABECALHO_SEGREDO,
    EvolutionGateway,
    extrair_mensagens_evolution,
)

CHAVE = "chave-global-do-evolution"
SEGREDO = "segredo-do-webhook"
PNG = "iVBORw0KGgoAAAANSUhEUg=="


class Servidor:
    """Evolution de mentira: guarda se a instância existe e em que estado ela está."""

    def __init__(self, estado: str | None = None) -> None:
        self.estado = estado  # None = instância inexistente
        self.chamadas: list[tuple[str, str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        corpo = json.loads(request.content) if request.content else None
        self.chamadas.append((request.method, request.url.path, corpo))
        assert request.headers["apikey"] == CHAVE  # toda chamada autenticada, só por header
        assert CHAVE not in str(request.url)
        caminho = request.url.path
        if caminho.startswith("/instance/connectionState"):
            if self.estado is None:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(
                200, json={"instance": {"instanceName": "acai", "state": self.estado}}
            )
        if caminho == "/instance/create":
            self.estado = "connecting"
            return httpx.Response(201, json={"instance": {"instanceName": "acai"}})
        if caminho.startswith("/instance/connect"):
            return httpx.Response(
                200, json={"base64": "data:image/png;base64," + PNG, "code": "2@abc", "count": 1}
            )
        if caminho.startswith("/instance/fetchInstances"):
            return httpx.Response(200, json=[{"ownerJid": "5511987651234@s.whatsapp.net"}])
        if caminho.startswith("/instance/logout"):
            self.estado = "close"
            return httpx.Response(200, json={"status": "SUCCESS"})
        if caminho.startswith("/message/sendText"):
            return httpx.Response(201, json={"key": {"id": "x"}})
        return httpx.Response(200, json={})  # /webhook/set


def _gateway(servidor: Servidor) -> EvolutionGateway:
    return EvolutionGateway(
        "http://evolution:8080/",
        CHAVE,
        "acai",
        "http://api:8000/webhooks/whatsapp/evolution",
        SEGREDO,
        transport=httpx.MockTransport(servidor),
    )


async def test_iniciar_cria_a_instancia_com_webhook_e_devolve_o_qr() -> None:
    servidor = Servidor(estado=None)
    estado = await _gateway(servidor).iniciar()
    assert estado.status == "aguardando_qr"
    assert estado.qrcode == "data:image/png;base64," + PNG
    [(_, _, criar)] = [c for c in servidor.chamadas if c[1] == "/instance/create"]
    assert criar["instanceName"] == "acai" and criar["qrcode"] is True
    assert criar["webhook"]["url"] == "http://api:8000/webhooks/whatsapp/evolution"
    assert criar["webhook"]["headers"] == {CABECALHO_SEGREDO: SEGREDO}
    assert "MESSAGES_UPSERT" in criar["webhook"]["events"]


async def test_iniciar_com_instancia_existente_so_renova_o_qr() -> None:
    servidor = Servidor(estado="connecting")
    estado = await _gateway(servidor).iniciar()
    assert estado.status == "aguardando_qr" and estado.qrcode is not None
    assert not [c for c in servidor.chamadas if c[1] == "/instance/create"]
    assert [c for c in servidor.chamadas if c[1].startswith("/webhook/set")]  # garante o webhook


async def test_qr_sem_prefixo_vira_data_uri() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "connectionState" in request.url.path:
            return httpx.Response(200, json={"instance": {"state": "connecting"}})
        if "connect" in request.url.path:
            return httpx.Response(200, json={"base64": PNG})
        return httpx.Response(200, json={})

    api = EvolutionGateway(
        "http://e", CHAVE, "acai", "http://a", SEGREDO, transport=httpx.MockTransport(handler)
    )
    assert (await api.iniciar()).qrcode == "data:image/png;base64," + PNG


async def test_ja_conectado_nao_gera_qr_e_mostra_o_numero_mascarado() -> None:
    servidor = Servidor(estado="open")
    estado = await _gateway(servidor).iniciar()
    assert estado.status == "conectado" and estado.qrcode is None
    assert estado.numero_mascarado == "+55 •• •••••-1234"
    assert "98765" not in str(estado)
    assert not [c for c in servidor.chamadas if c[1] == "/instance/connect/acai"]


async def test_estado_mapeia_os_status_do_gateway() -> None:
    for bruto, esperado in (
        ("open", "conectado"),
        ("connecting", "aguardando_qr"),
        ("close", "desconectado"),
    ):
        assert (await _gateway(Servidor(estado=bruto)).estado()).status == esperado
    assert (await _gateway(Servidor(estado=None)).estado()).status == "desconectado"


async def test_desconectar_faz_logout() -> None:
    servidor = Servidor(estado="open")
    await _gateway(servidor).desconectar()
    assert servidor.estado == "close"


async def test_gateway_fora_do_ar_levanta_sem_vazar_a_chave() -> None:
    def cai(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem rede")

    api = EvolutionGateway(
        "http://e", CHAVE, "acai", "http://a", SEGREDO, transport=httpx.MockTransport(cai)
    )
    with pytest.raises(GatewayIndisponivel) as erro:
        await api.iniciar()
    assert CHAVE not in str(erro.value)
    with pytest.raises(EnvioFalhou):
        await api.enviar_texto("5511987651234", "oi")

    api500 = EvolutionGateway(
        "http://e",
        CHAVE,
        "acai",
        "http://a",
        SEGREDO,
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
    )
    with pytest.raises(GatewayIndisponivel):
        await api500.estado()
    with pytest.raises(EnvioFalhou):
        await api500.enviar_texto("5511987651234", "oi")


async def test_enviar_texto() -> None:
    servidor = Servidor(estado="open")
    await _gateway(servidor).enviar_texto("5511987651234", "olá")
    [(metodo, caminho, corpo)] = servidor.chamadas
    assert (metodo, caminho) == ("POST", "/message/sendText/acai")
    assert corpo == {"number": "5511987651234", "text": "olá"}


def test_seguranca_do_webhook_evolution() -> None:
    seg = SegurancaWebhookEvolution(SEGREDO)
    assert seg.verificar_assinatura(b"", SEGREDO)
    assert not seg.verificar_assinatura(b"", None)
    assert not seg.verificar_assinatura(b"", "outro")
    assert not seg.verificar_assinatura(b"", "")
    assert not SegurancaWebhookEvolution("").verificar_assinatura(b"", "")  # segredo vazio não vale
    assert seg.verificar_token("subscribe", SEGREDO) is False


# --- payload do webhook -------------------------------------------------------------------


def _upsert(
    chave: dict[str, Any] | None = None, mensagem: Any = None, **extra: Any
) -> dict[str, Any]:
    data = {
        "key": {"remoteJid": "5511987651234@s.whatsapp.net", "fromMe": False, "id": "3EB0A1"},
        "pushName": "Maria",
        "message": {"conversation": "quero um açaí"},
        "messageType": "conversation",
        **extra,
    }
    if chave is not None:
        data["key"] = {**data["key"], **chave}
    if mensagem is not None:
        data["message"] = mensagem
    return {"event": "messages.upsert", "instance": "acai", "data": data}


def test_mensagem_de_texto() -> None:
    [m] = extrair_mensagens_evolution(_upsert())
    assert (m.message_id, m.wa_id, m.tipo, m.texto, m.nome_perfil) == (
        "3EB0A1",
        "5511987651234",
        "text",
        "quero um açaí",
        "Maria",
    )


def test_texto_estendido_e_nome_de_evento_em_maiusculas() -> None:
    payload = _upsert(
        mensagem={"extendedTextMessage": {"text": "com granola"}}, messageType="extendedTextMessage"
    )
    payload["event"] = "MESSAGES_UPSERT"
    [m] = extrair_mensagens_evolution(payload)
    assert m.tipo == "text" and m.texto == "com granola"


def test_data_como_lista() -> None:
    payload = _upsert()
    payload["data"] = [
        payload["data"],
        {**payload["data"], "key": {**payload["data"]["key"], "id": "B2"}},
    ]
    assert [m.message_id for m in extrair_mensagens_evolution(payload)] == ["3EB0A1", "B2"]


def test_audio_chega_como_nao_texto() -> None:
    [m] = extrair_mensagens_evolution(
        _upsert(mensagem={"audioMessage": {"url": "x"}}, messageType="audioMessage")
    )
    assert m.tipo == "audioMessage" and m.texto is None


@pytest.mark.parametrize(
    "payload",
    [
        _upsert(chave={"fromMe": True}),  # o que o dono digitou
        _upsert(chave={"remoteJid": "120363000000000000@g.us"}),  # grupo
        _upsert(chave={"remoteJid": "status@broadcast"}),
        _upsert(chave={"remoteJid": "1203630@newsletter"}),
        _upsert(chave={"remoteJid": "abc@lid"}),  # sem número real para responder
        _upsert(chave={"id": ""}),
        _upsert(mensagem={"reactionMessage": {}}, messageType="reactionMessage"),
        _upsert(mensagem={"protocolMessage": {}}, messageType="protocolMessage"),
        {"event": "connection.update", "data": {"state": "open"}},
        {"event": "qrcode.updated", "data": {"qrcode": {"base64": PNG}}},
        {"event": "messages.upsert", "data": None},
        {"event": "messages.upsert", "data": {"key": "x"}},
        {},
        [],
        None,
        "texto",
    ],
)
def test_ignora_o_que_nao_e_conversa_do_cliente(payload: Any) -> None:
    assert extrair_mensagens_evolution(payload) == []


def test_contato_lid_com_numero_informado_pelo_gateway() -> None:
    payload = _upsert(chave={"remoteJid": "abc@lid", "senderPn": "5511911112222@s.whatsapp.net"})
    [m] = extrair_mensagens_evolution(payload)
    assert m.wa_id == "5511911112222"


# --- configuração -------------------------------------------------------------------------

BASE: dict[str, Any] = {
    "database_url": "sqlite+aiosqlite:///:memory:",
    "secret_key": "x" * 40,
    "environment": "production",
    "redis_url": "redis://:senha@redis:6379/0",
    "allowed_hosts": ["api.acai.com.br"],
    "metrics_token": "token-de-metricas",
    "bot_ativo": True,
    "whatsapp_provider": "evolution",
    "gemini_api_key": "chave",
    "evolution_api_url": "http://evolution:8080",
    "evolution_api_key": "k",
    "evolution_webhook_url": "http://api:8000/webhooks/whatsapp/evolution",
    "evolution_webhook_secret": "s",
}


def _settings(**extra: Any) -> Settings:
    return Settings(_env_file=None, **{**BASE, **extra})  # type: ignore[call-arg]


def test_producao_com_evolution_nao_exige_os_segredos_da_meta() -> None:
    assert _settings().whatsapp_provider == "evolution"


@pytest.mark.parametrize(
    "campo",
    [
        "evolution_api_key",
        "evolution_webhook_secret",
        "evolution_api_url",
        "evolution_webhook_url",
        "gemini_api_key",
    ],
)
def test_producao_com_evolution_sem_config_nao_sobe(campo: str) -> None:
    dados = {k: v for k, v in BASE.items() if k != campo}
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **dados)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        _settings(**{campo: "troque-por-algo"})


def test_provedor_padrao_e_a_api_oficial_e_segredos_nao_aparecem_no_repr() -> None:
    padrao = Settings(  # type: ignore[call-arg]
        _env_file=None, database_url="sqlite+aiosqlite:///:memory:", secret_key="x" * 40
    )
    assert padrao.whatsapp_provider == "cloud" and padrao.bot_numeros_permitidos == []
    assert "chave-global" not in repr(_settings(evolution_api_key="chave-global"))
