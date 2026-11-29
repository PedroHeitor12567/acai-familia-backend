"""Middlewares ASGI puros (sem `BaseHTTPMiddleware`, que quebra streaming/SSE e contextvars).

Da camada de fora para dentro: contexto da requisição (request_id + log de acesso + métricas),
hosts confiáveis, CORS, cabeçalhos de segurança e limite de corpo em stream.
"""

import json
import logging
import time
import uuid
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.application.shared.contexto import request_id_var, usuario_id_var
from app.config import Settings
from app.infrastructure.observabilidade.logging import request_id_valido
from app.infrastructure.observabilidade.metricas import HTTP_DURACAO, HTTP_REQUESTS

log = logging.getLogger("app.http")

_ROTA_DESCONHECIDA = "/desconhecida"  # 404 e afins: nunca o path real (cardinalidade e vazamento)
_CORPO_GRANDE = {"code": "corpo_grande_demais", "detail": "Corpo da requisição grande demais"}


def _rota(scope: Scope) -> str:
    rota = scope.get("route")
    caminho = getattr(rota, "path", None)
    return str(caminho) if caminho else _ROTA_DESCONHECIDA


class ContextoRequisicaoMiddleware:
    """`request_id` (aceita o do cliente só se válido), header de resposta e log de acesso sem
    query string: só método, rota (template), status e duração."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cabecalho = MutableHeaders(scope=scope).get("x-request-id")
        rid = request_id_valido(cabecalho) or str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = rid
        token_rid = request_id_var.set(rid)
        token_usuario = usuario_id_var.set(None)
        inicio = time.perf_counter()
        status = 500

        async def enviar(msg: Message) -> None:
            nonlocal status
            if msg["type"] == "http.response.start":
                status = int(msg["status"])
                MutableHeaders(scope=msg)["X-Request-ID"] = rid
            await send(msg)

        try:
            await self.app(scope, receive, enviar)
        except Exception:
            # O handler de 500 responde; o traceback vai só para o log, com este request_id.
            log.error("erro não tratado", exc_info=True)
            raise
        finally:
            duracao = time.perf_counter() - inicio
            rota = _rota(scope)
            metodo = str(scope.get("method", ""))
            HTTP_REQUESTS.labels(metodo, rota, str(status)).inc()
            HTTP_DURACAO.labels(metodo, rota).observe(duracao)
            log.info(
                "requisição",
                extra={
                    "metodo": metodo,
                    "rota": rota,
                    "status": status,
                    "duracao_ms": round(duracao * 1000, 1),
                },
            )
            usuario_id_var.reset(token_usuario)
            request_id_var.reset(token_rid)


class LimiteCorpoMiddleware:
    """413 `corpo_grande_demais` em **qualquer** rota, com ou sem `Content-Length`: conta os
    bytes que o app realmente lê (transferência em pedaços não escapa)."""

    def __init__(self, app: ASGIApp, maximo: int) -> None:
        self.app = app
        self.maximo = maximo

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        tamanho = MutableHeaders(scope=scope).get("content-length")
        if tamanho and tamanho.isdigit() and int(tamanho) > self.maximo:
            await self._recusar(send)
            return

        lidos = 0
        iniciou = False  # o app já começou a responder
        recusou = False  # nós já respondemos 413

        async def enviar(msg: Message) -> None:
            nonlocal iniciou
            if recusou:
                return  # o 413 já saiu; a resposta do app (abortado) é descartada
            if msg["type"] == "http.response.start":
                iniciou = True
            await send(msg)

        async def ler() -> Message:
            nonlocal lidos, recusou
            msg = await receive()
            if msg["type"] == "http.request" and not recusou:
                lidos += len(msg.get("body", b""))
                if lidos > self.maximo and not iniciou:
                    recusou = True
                    await self._recusar(send)
                    # Para o app de ler mais: ele vê o cliente "desconectar".
                    return {"type": "http.disconnect"}
            return msg

        try:
            await self.app(scope, ler, enviar)
        except Exception:
            if not recusou:
                raise
            # O 413 já saiu; o app abortou a leitura (ClientDisconnect): não é erro do servidor.

    @staticmethod
    async def _recusar(send: Send) -> None:
        corpo = json.dumps(_CORPO_GRANDE).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(corpo)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": corpo})


_SEM_CSP = ("/docs", "/redoc", "/openapi.json")


class CabecalhosSegurancaMiddleware:
    def __init__(self, app: ASGIApp, producao: bool) -> None:
        self.app = app
        self.producao = producao

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        caminho = str(scope.get("path", ""))

        async def enviar(msg: Message) -> None:
            if msg["type"] == "http.response.start":
                h = MutableHeaders(scope=msg)
                h["X-Content-Type-Options"] = "nosniff"
                h["X-Frame-Options"] = "DENY"
                h["Referrer-Policy"] = "no-referrer"
                h["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
                if self.producao or not caminho.startswith(_SEM_CSP):
                    h["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
                if caminho.startswith("/auth/"):
                    h["Cache-Control"] = "no-store"
                if self.producao:
                    h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            await send(msg)

        await self.app(scope, receive, enviar)


# Healthcheck do container e smoke test entram por aqui, com o Host interno.
_HOSTS_INTERNOS = ["127.0.0.1", "localhost"]


def register_middleware(app: FastAPI, settings: Settings) -> None:
    """`add_middleware` empilha por último = mais externo; por isso a ordem é invertida."""
    app.add_middleware(LimiteCorpoMiddleware, maximo=settings.max_body_bytes)
    app.add_middleware(CabecalhosSegurancaMiddleware, producao=settings.is_production)
    cors: dict[str, Any] = {
        "allow_origins": settings.cors_origins,  # lista explícita, nunca "*"
        "allow_credentials": False,  # autenticação é por header Bearer, sem cookies
        "allow_methods": ["GET", "POST", "PUT", "PATCH", "DELETE"],
        "allow_headers": ["Authorization", "Content-Type", "X-Request-ID"],
        "expose_headers": ["X-Request-ID"],
    }
    app.add_middleware(CORSMiddleware, **cors)
    if settings.allowed_hosts:
        app.add_middleware(
            TrustedHostMiddleware, allowed_hosts=[*settings.allowed_hosts, *_HOSTS_INTERNOS]
        )
    app.add_middleware(ContextoRequisicaoMiddleware)
