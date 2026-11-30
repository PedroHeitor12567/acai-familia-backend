"""Gateway Evolution API (Baileys): conexão por QR code, envio e webhook.

ATENÇÃO: é um cliente **não oficial** do WhatsApp (simula o WhatsApp Web). Viola os termos do
WhatsApp e o número pode ser banido. Os formatos abaixo seguem a documentação do Evolution v2,
mas variam entre versões: o adaptador é tolerante, e a primeira conexão real é o teste de fato.

A chave da API só vai no header `apikey`; nada daqui (chave, URL, corpo) é logado nem entra na
mensagem das exceções.
"""

import logging
from typing import Any

import httpx

from app.application.bot.ports import EstadoConexao
from app.domain.bot.entidades import MensagemEntrada
from app.domain.bot.erros import EnvioFalhou
from app.domain.bot.regras import mascarar_wa_id
from app.domain.exceptions import GatewayIndisponivel

_log = logging.getLogger("app.bot")

EVENTOS = ["MESSAGES_UPSERT", "CONNECTION_UPDATE", "QRCODE_UPDATED"]
CABECALHO_SEGREDO = "x-webhook-secret"
_PREFIXO_PNG = "data:image/png;base64,"
_USUARIO = "@s.whatsapp.net"
_LID = "@lid"
# Tipos que não são mensagem do cliente: não geram resposta nenhuma.
_IGNORADOS = {
    "protocolMessage",
    "reactionMessage",
    "senderKeyDistributionMessage",
    "messageContextInfo",
    "editedMessage",
    "pollUpdateMessage",
}


class EvolutionGateway:
    """Implementa `Mensageiro` e `ConexaoWhatsapp` sobre o Evolution API."""

    def __init__(
        self,
        url: str,
        api_key: str,
        instancia: str,
        webhook_url: str,
        webhook_secret: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = url.rstrip("/")
        self._chave = api_key
        self._instancia = instancia
        self._webhook_url = webhook_url
        self._webhook_secret = webhook_secret
        self._timeout = timeout_s
        self._transport = transport

    # --- HTTP -------------------------------------------------------------------------------

    async def _chamar(
        self, metodo: str, caminho: str, corpo: dict[str, Any] | None = None
    ) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
                return await http.request(
                    metodo,
                    f"{self._base}{caminho}",
                    json=corpo,
                    headers={"apikey": self._chave},
                )
        except httpx.HTTPError as erro:
            raise GatewayIndisponivel(type(erro).__name__) from None

    def _config_webhook(self) -> dict[str, Any]:
        return {
            "url": self._webhook_url,
            "byEvents": False,
            "base64": False,
            "headers": {CABECALHO_SEGREDO: self._webhook_secret},
            "events": EVENTOS,
        }

    # --- Mensageiro -------------------------------------------------------------------------

    async def enviar_texto(self, wa_id: str, texto: str) -> None:
        try:
            r = await self._chamar(
                "POST", f"/message/sendText/{self._instancia}", {"number": wa_id, "text": texto}
            )
        except GatewayIndisponivel as erro:
            raise EnvioFalhou(str(erro)) from None
        if r.status_code >= 300:
            raise EnvioFalhou(f"http_{r.status_code}")

    # --- ConexaoWhatsapp --------------------------------------------------------------------

    async def estado(self) -> EstadoConexao:
        try:
            return await self._estado()
        except GatewayIndisponivel as erro:
            _log.warning("bot: gateway indisponível em estado (%s)", erro)
            raise

    async def _estado(self) -> EstadoConexao:
        r = await self._chamar("GET", f"/instance/connectionState/{self._instancia}")
        if r.status_code == 404:
            return EstadoConexao("desconectado")
        if r.status_code >= 300:
            raise GatewayIndisponivel(f"http_{r.status_code}")
        status = _status(_valor(r, "instance", "state") or _valor(r, "state"))
        numero = await self._numero() if status == "conectado" else None
        return EstadoConexao(status, None, numero)

    async def iniciar(self) -> EstadoConexao:
        try:
            return await self._iniciar()
        except GatewayIndisponivel as erro:
            # `erro` é só o código (http_403) ou o tipo da exceção: sem chave, URL nem corpo.
            _log.warning("bot: gateway indisponível ao iniciar a conexão (%s)", erro)
            raise

    async def _iniciar(self) -> EstadoConexao:
        atual = await self._estado()
        if atual.status == "conectado":
            return atual
        if atual.status == "desconectado":
            await self._criar_instancia()
        else:
            await self._configurar_webhook()
        r = await self._chamar("GET", f"/instance/connect/{self._instancia}")
        if r.status_code >= 300:
            raise GatewayIndisponivel(f"http_{r.status_code}")
        qr = _qrcode(r)
        # Sem QR ainda (a sessão está subindo): o front tenta de novo em alguns segundos.
        return EstadoConexao("aguardando_qr", qr)

    async def desconectar(self) -> None:
        r = await self._chamar("DELETE", f"/instance/logout/{self._instancia}")
        if r.status_code >= 300 and r.status_code != 404:
            raise GatewayIndisponivel(f"http_{r.status_code}")

    async def _criar_instancia(self) -> None:
        r = await self._chamar(
            "POST",
            "/instance/create",
            {
                "instanceName": self._instancia,
                "qrcode": True,
                "integration": "WHATSAPP-BAILEYS",
                "webhook": self._config_webhook(),
            },
        )
        if r.status_code >= 300:
            raise GatewayIndisponivel(f"http_{r.status_code}")

    async def _configurar_webhook(self) -> None:
        """Garante o webhook mesmo em instância já existente (melhor esforço)."""
        await self._chamar(
            "POST",
            f"/webhook/set/{self._instancia}",
            {"webhook": {**self._config_webhook(), "enabled": True}},
        )

    async def _numero(self) -> str | None:
        try:
            r = await self._chamar(
                "GET", f"/instance/fetchInstances?instanceName={self._instancia}"
            )
            dono = _primeiro(r.json())
        except (GatewayIndisponivel, ValueError):
            return None
        jid = (
            dono.get("ownerJid") or dono.get("number") or (dono.get("instance") or {}).get("owner")
        )
        return mascarar_wa_id(str(jid).split("@")[0]) if jid else None


def _valor(r: httpx.Response, *caminho: str) -> Any:
    try:
        atual: Any = r.json()
    except ValueError:
        return None
    for chave in caminho:
        if not isinstance(atual, dict):
            return None
        atual = atual.get(chave)
    return atual


def _primeiro(corpo: Any) -> dict[str, Any]:
    if isinstance(corpo, list):
        corpo = corpo[0] if corpo else {}
    return corpo if isinstance(corpo, dict) else {}


def _status(estado: Any) -> Any:
    return {"open": "conectado", "connecting": "aguardando_qr"}.get(str(estado), "desconectado")


def _qrcode(r: httpx.Response) -> str | None:
    """O QR vem em `base64` (data URI ou só o PNG em base64); `code` é o texto bruto, que o
    painel não consegue desenhar sozinho, então não é devolvido."""
    bruto = _valor(r, "base64") or _valor(r, "qrcode", "base64")
    if not isinstance(bruto, str) or not bruto:
        return None
    return bruto if bruto.startswith("data:") else _PREFIXO_PNG + bruto


# --- webhook ------------------------------------------------------------------------------


def extrair_mensagens_evolution(payload: Any) -> list[MensagemEntrada]:
    """Mensagens recebidas de contatos. Nunca levanta. Ignora tudo que não é conversa 1:1 do
    cliente: grupos, status, canais, mensagens do próprio dono (`fromMe`), reações e eventos
    de conexão."""
    if not isinstance(payload, dict):
        return []
    evento = str(payload.get("event", "")).lower().replace("_", ".")
    if evento != "messages.upsert":
        return []
    dados = payload.get("data")
    brutas = dados if isinstance(dados, list) else [dados]
    encontradas = []
    for bruta in brutas[:100]:
        mensagem = _mensagem(bruta)
        if mensagem is not None:
            encontradas.append(mensagem)
        else:
            # O webhook responde 200 mesmo assim: sem este log, o descarte seria invisível.
            _log.warning("bot: mensagem do gateway descartada (%s)", _motivo_descarte(bruta))
    return encontradas


def _motivo_descarte(bruta: Any) -> str:
    """Só categorias e sufixos de JID: nenhum número, nome ou texto do cliente."""
    if not isinstance(bruta, dict):
        return "formato"
    chave = bruta.get("key")
    if not isinstance(chave, dict):
        return "sem_key"
    if chave.get("fromMe") is True:
        return "from_me"
    jids = {
        campo: str(chave[campo]).split("@")[-1]
        for campo in ("remoteJid", "remoteJidAlt", "senderPn")
        if isinstance(chave.get(campo), str) and "@" in chave[campo]
    }
    if _jid_de_usuario(chave) is None:
        return f"jid_sem_numero {jids}"
    return f"tipo_ignorado {bruta.get('messageType')}"


def _mensagem(bruta: Any) -> MensagemEntrada | None:
    if not isinstance(bruta, dict):
        return None
    chave = bruta.get("key")
    if not isinstance(chave, dict) or chave.get("fromMe") is True:
        return None
    message_id = chave.get("id")
    jid = _jid_de_usuario(chave)
    if not isinstance(message_id, str) or not message_id or jid is None:
        return None

    conteudo = bruta.get("message")
    conteudo = conteudo if isinstance(conteudo, dict) else {}
    tipo_bruto = str(bruta.get("messageType") or next(iter(conteudo), "")) or "desconhecido"
    if tipo_bruto in _IGNORADOS or (not conteudo and tipo_bruto == "desconhecido"):
        return None
    texto = _texto(conteudo)
    nome = bruta.get("pushName")
    return MensagemEntrada(
        message_id=message_id,
        wa_id=_wa_id(jid),
        tipo="text" if texto is not None else tipo_bruto[:20],
        texto=texto,
        nome_perfil=nome if isinstance(nome, str) else None,
    )


def _jid_de_usuario(chave: dict[str, Any]) -> str | None:
    """Só conversa 1:1. Prefere o número real (`@s.whatsapp.net`); se o gateway só informar o
    identificador oculto (`@lid`), usa-o: é o único endereço para onde dá para responder."""
    for campo in ("remoteJid", "remoteJidAlt", "senderPn"):
        jid = chave.get(campo)
        if isinstance(jid, str) and jid.endswith(_USUARIO) and jid.split("@")[0].isdigit():
            return jid
    for campo in ("remoteJid", "remoteJidAlt", "senderPn"):
        jid = chave.get(campo)
        if isinstance(jid, str) and jid.endswith(_LID) and jid.split("@")[0].isdigit():
            return jid
    return None


def _wa_id(jid: str) -> str:
    """Número puro para `@s.whatsapp.net`; `<id>@lid` mantém o sufixo (senão a resposta iria
    para um número que não existe)."""
    return jid if jid.endswith(_LID) else jid.split("@")[0]


def _texto(conteudo: dict[str, Any]) -> str | None:
    simples = conteudo.get("conversation")
    if isinstance(simples, str):
        return simples
    estendida = conteudo.get("extendedTextMessage")
    texto = estendida.get("text") if isinstance(estendida, dict) else None
    return texto if isinstance(texto, str) else None
