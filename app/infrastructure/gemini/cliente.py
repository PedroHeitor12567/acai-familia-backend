import json
import time
from typing import Any

import httpx

from app.domain.bot.entidades import CardapioAtivo
from app.domain.bot.erros import InterpretadorIndisponivel
from app.infrastructure.gemini.prompt import INSTRUCOES, esquema_resposta, montar_conteudo
from app.infrastructure.observabilidade.metricas import GEMINI_LATENCIA

_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiInterpretador:
    """Chama o Gemini pedindo JSON com schema imposto e devolve o JSON **sem validar**.

    Sem ferramentas nem acesso ao banco: o modelo só devolve texto estruturado. A chave vai no
    header (nunca na URL) e nada daqui (chave, prompt, resposta) é logado.
    """

    def __init__(
        self,
        api_key: str,
        modelo: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._chave = api_key
        self._url = f"{_BASE}/{modelo}:generateContent"
        self._timeout = timeout_s
        self._transport = transport

    async def interpretar(self, texto: str, cardapio: CardapioAtivo) -> Any:
        corpo = {
            "systemInstruction": {"parts": [{"text": INSTRUCOES}]},
            "contents": [{"role": "user", "parts": [{"text": montar_conteudo(texto, cardapio)}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": esquema_resposta(),
            },
        }
        inicio = time.perf_counter()
        try:
            resposta = await self._chamar(corpo)
        finally:
            GEMINI_LATENCIA.observe(time.perf_counter() - inicio)
        try:
            candidato = resposta["candidates"][0]
            conteudo = candidato["content"]["parts"][0]["text"]
            return json.loads(conteudo)
        except (KeyError, IndexError, TypeError, ValueError):
            raise InterpretadorIndisponivel("resposta_invalida") from None

    async def _chamar(self, corpo: dict[str, Any]) -> Any:
        """1 nova tentativa, só para erro de rede e 5xx."""
        ultimo = "erro"
        for _ in range(2):
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport
                ) as http:
                    r = await http.post(
                        self._url, json=corpo, headers={"x-goog-api-key": self._chave}
                    )
            except httpx.HTTPError as erro:
                ultimo = type(erro).__name__
                continue
            if r.status_code >= 500:
                ultimo = f"http_{r.status_code}"
                continue
            if r.status_code >= 300:
                raise InterpretadorIndisponivel(f"http_{r.status_code}")
            try:
                return r.json()
            except ValueError:
                raise InterpretadorIndisponivel("resposta_invalida") from None
        raise InterpretadorIndisponivel(ultimo)
