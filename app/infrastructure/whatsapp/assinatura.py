import hashlib
import hmac

_PREFIXO = "sha256="


def validar_assinatura(corpo: bytes, cabecalho: str | None, segredo: str) -> bool:
    """`X-Hub-Signature-256` = `sha256=` + HMAC-SHA256(corpo bruto, app secret).

    Comparação em tempo constante; ausente, sem o prefixo ou com qualquer byte diferente
    do corpo devolve False.
    """
    if not cabecalho or not segredo or not cabecalho.startswith(_PREFIXO):
        return False
    esperado = hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(cabecalho[len(_PREFIXO) :].encode(), esperado.encode())


def validar_verify_token(recebido: str | None, esperado: str) -> bool:
    if not recebido or not esperado:
        return False
    return hmac.compare_digest(recebido.encode(), esperado.encode())


class SegurancaWebhookMeta:
    """Implementa a porta `SegurancaWebhook` com os segredos da Meta (vindos do ambiente)."""

    def __init__(self, app_secret: str, verify_token: str) -> None:
        self._segredo = app_secret
        self._token = verify_token

    def verificar_assinatura(self, corpo: bytes, cabecalho: str | None) -> bool:
        return validar_assinatura(corpo, cabecalho, self._segredo)

    def verificar_token(self, modo: str | None, token: str | None) -> bool:
        return modo == "subscribe" and validar_verify_token(token, self._token)


class SegurancaWebhookEvolution:
    """O Evolution não assina o corpo: ele reenvia o header configurado na criação da instância
    (`x-webhook-secret`). Comparação em tempo constante, e segredo vazio nunca vale."""

    def __init__(self, segredo: str) -> None:
        self._segredo = segredo

    def verificar_assinatura(self, corpo: bytes, cabecalho: str | None) -> bool:
        return validar_verify_token(cabecalho, self._segredo)

    def verificar_token(self, modo: str | None, token: str | None) -> bool:
        return False  # não há handshake GET neste provedor
