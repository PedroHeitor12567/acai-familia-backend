"""Webhook da Cloud API da Meta. Sem JWT: a autenticidade vem só do token (GET) e da assinatura
HMAC sobre o corpo bruto (POST). Responde 200 na hora; o trabalho pesado roda depois."""

import json
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.bootstrap.container import SettingsDep
from app.domain.exceptions import AssinaturaInvalida, PermissaoNegada
from app.interfaces.http.deps import (
    ProcessadorBotDep,
    ReceberMensagensDep,
    ReceberMensagensEvolutionDep,
    SegurancaEvolutionDep,
    SegurancaWebhookDep,
)

router = APIRouter(prefix="/webhooks/whatsapp", tags=["whatsapp"])


@router.get("", response_class=PlainTextResponse)
async def verificar_webhook(
    seguranca: SegurancaWebhookDep,
    modo: Annotated[str | None, Query(alias="hub.mode")] = None,
    token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    desafio: Annotated[str | None, Query(alias="hub.challenge", max_length=256)] = None,
) -> str:
    """Handshake: devolve o `hub.challenge` em texto puro se o token confere."""
    if not seguranca.verificar_token(modo, token) or desafio is None:
        raise PermissaoNegada
    return desafio


@router.post("")
async def receber_webhook(
    request: Request,
    tarefas: BackgroundTasks,
    settings: SettingsDep,
    seguranca: SegurancaWebhookDep,
    caso: ReceberMensagensDep,
    processar: ProcessadorBotDep,
) -> JSONResponse:
    corpo = await _ler_corpo(request, settings.max_body_bytes)
    if corpo is None:
        return JSONResponse(
            status_code=413,
            content={"code": "corpo_grande_demais", "detail": "Corpo da requisição grande demais"},
        )
    # Nada é processado nem gravado antes da assinatura (corpo bruto, tempo constante).
    if not seguranca.verificar_assinatura(corpo, request.headers.get("X-Hub-Signature-256")):
        raise AssinaturaInvalida
    try:
        payload = json.loads(corpo)
    except ValueError:
        payload = None
    for mensagem in await caso.executar(payload):
        tarefas.add_task(processar, mensagem.message_id)
    return JSONResponse({"status": "ok"})


async def _ler_corpo(request: Request, limite: int) -> bytes | None:
    """Lê o corpo bruto e aborta ao passar do limite (a checagem do middleware só olha o
    `Content-Length`, que pode faltar em transferência em pedaços)."""
    partes: list[bytes] = []
    total = 0
    async for pedaco in request.stream():
        total += len(pedaco)
        if total > limite:
            return None
        partes.append(pedaco)
    return b"".join(partes)


@router.post("/evolution")
async def receber_webhook_evolution(
    request: Request,
    tarefas: BackgroundTasks,
    settings: SettingsDep,
    seguranca: SegurancaEvolutionDep,
    caso: ReceberMensagensEvolutionDep,
    processar: ProcessadorBotDep,
) -> JSONResponse:
    """Webhook do gateway de QR code. Autenticado pelo header `x-webhook-secret` (o gateway
    não assina o corpo); sem o segredo certo nada é lido nem gravado."""
    if not seguranca.verificar_assinatura(b"", request.headers.get("x-webhook-secret")):
        raise AssinaturaInvalida
    corpo = await _ler_corpo(request, settings.max_body_bytes)
    if corpo is None:
        return JSONResponse(
            status_code=413,
            content={"code": "corpo_grande_demais", "detail": "Corpo da requisição grande demais"},
        )
    try:
        payload = json.loads(corpo)
    except ValueError:
        payload = None
    for mensagem in await caso.executar(payload):
        tarefas.add_task(processar, mensagem.message_id)
    return JSONResponse({"status": "ok"})
