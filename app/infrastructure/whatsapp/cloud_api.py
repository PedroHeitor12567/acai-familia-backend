import httpx

from app.domain.bot.erros import EnvioFalhou

_BASE = "https://graph.facebook.com"


class CloudApiMensageiro:
    """Envia texto pela Graph API da Meta. O token só vai no header `Authorization`; nada daqui
    (URL, corpo, token) é logado nem entra na mensagem das exceções."""

    def __init__(
        self,
        access_token: str,
        phone_number_id: str,
        graph_version: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = access_token
        self._url = f"{_BASE}/{graph_version}/{phone_number_id}/messages"
        self._timeout = timeout_s
        self._transport = transport

    async def enviar_texto(self, wa_id: str, texto: str) -> None:
        corpo = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": wa_id,
            "type": "text",
            "text": {"preview_url": False, "body": texto},
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
                resposta = await http.post(
                    self._url, json=corpo, headers={"Authorization": f"Bearer {self._token}"}
                )
        except httpx.HTTPError as erro:
            raise EnvioFalhou(type(erro).__name__) from None
        if resposta.status_code >= 300:
            raise EnvioFalhou(f"http_{resposta.status_code}")
