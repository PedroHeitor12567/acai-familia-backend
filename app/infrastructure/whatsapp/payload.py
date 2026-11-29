"""Extrai as mensagens do JSON da Cloud API da Meta. Nunca levanta: payload malformado ou com
só `statuses` (entregue/lido) resulta em lista vazia."""

from typing import Any

from app.domain.bot.entidades import MensagemEntrada

_MAX_MENSAGENS_POR_POST = 100


def _lista(valor: Any) -> list[Any]:
    return valor if isinstance(valor, list) else []


def extrair_mensagens(payload: Any) -> list[MensagemEntrada]:
    if not isinstance(payload, dict):
        return []
    encontradas: list[MensagemEntrada] = []
    for entry in _lista(payload.get("entry")):
        if not isinstance(entry, dict):
            continue
        for change in _lista(entry.get("changes")):
            valor = change.get("value") if isinstance(change, dict) else None
            if not isinstance(valor, dict):
                continue
            perfis = _perfis(valor)
            for bruta in _lista(valor.get("messages")):
                mensagem = _mensagem(bruta, perfis)
                if mensagem is not None:
                    encontradas.append(mensagem)
                if len(encontradas) >= _MAX_MENSAGENS_POR_POST:
                    return encontradas
    return encontradas


def _perfis(valor: dict[str, Any]) -> dict[str, str]:
    perfis: dict[str, str] = {}
    for contato in _lista(valor.get("contacts")):
        if not isinstance(contato, dict):
            continue
        wa_id = contato.get("wa_id")
        perfil = contato.get("profile")
        nome = perfil.get("name") if isinstance(perfil, dict) else None
        if isinstance(wa_id, str) and isinstance(nome, str):
            perfis[wa_id] = nome
    return perfis


def _mensagem(bruta: Any, perfis: dict[str, str]) -> MensagemEntrada | None:
    if not isinstance(bruta, dict):
        return None
    message_id, origem, tipo = bruta.get("id"), bruta.get("from"), bruta.get("type")
    if not (isinstance(message_id, str) and isinstance(origem, str) and isinstance(tipo, str)):
        return None
    if not message_id or not origem:
        return None
    texto: str | None = None
    if tipo == "text":
        corpo = bruta.get("text")
        body = corpo.get("body") if isinstance(corpo, dict) else None
        texto = body if isinstance(body, str) else None
    return MensagemEntrada(
        message_id=message_id,
        wa_id=origem,
        tipo=tipo,
        texto=texto,
        nome_perfil=perfis.get(origem),
    )
