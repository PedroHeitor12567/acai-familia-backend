class InterpretadorIndisponivel(Exception):
    """Gemini fora do ar, timeout ou resposta que não é JSON (nunca carrega texto do cliente)."""


class InterpretacaoInvalida(Exception):
    """O JSON devolvido pelo modelo não obedece ao contrato (campo extra, tipo errado...)."""


class EnvioFalhou(Exception):
    """A API do WhatsApp recusou ou não respondeu (sem token nem corpo na mensagem)."""
