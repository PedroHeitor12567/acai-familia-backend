"""Entrega Web Push (VAPID) com `pywebpush`, que é síncrono: roda numa thread."""

import asyncio
import json
import logging

from pywebpush import WebPushException, webpush

from app.application.dispositivos.notificar_push import ResultadoPush
from app.domain.dispositivos.entidades import AssinaturaPush

_log = logging.getLogger("app.push")

_TTL_S = 3600  # um aviso de pedido que não chegou em 1 h perdeu o sentido
_TIMEOUT_S = 10


class WebPushVapid:
    def __init__(self, chave_privada: str, assunto: str) -> None:
        self._privada = chave_privada
        self._assunto = assunto

    async def enviar(self, assinatura: AssinaturaPush, mensagem: dict[str, str]) -> ResultadoPush:
        return await asyncio.to_thread(self._enviar, assinatura, mensagem)

    def _enviar(self, assinatura: AssinaturaPush, mensagem: dict[str, str]) -> ResultadoPush:
        try:
            webpush(
                subscription_info={
                    "endpoint": assinatura.endpoint,
                    "keys": {"p256dh": assinatura.p256dh, "auth": assinatura.auth},
                },
                data=json.dumps(mensagem, ensure_ascii=False),
                vapid_private_key=self._privada,
                vapid_claims={"sub": self._assunto},
                ttl=_TTL_S,
                timeout=_TIMEOUT_S,
            )
        except WebPushException as erro:
            status = getattr(erro.response, "status_code", None)
            if status in (404, 410):
                return "expirada"
            _log.warning("push: serviço recusou o envio (status=%s)", status)
            return "falha"
        except Exception as erro:
            _log.warning("push: falha no envio (%s)", type(erro).__name__)
            return "falha"
        return "ok"
