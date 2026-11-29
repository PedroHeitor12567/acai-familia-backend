"""Templates fixos das respostas (pt-BR). Sem lógica de negócio: tudo que tem preço, nome de
produto ou total é montado pelo backend; o modelo nunca redige esses trechos."""

SAUDACAO_PADRAO = (
    "Olá! Eu sou o assistente de pedidos do Açaí Família 🍇\n"
    "Posso anotar seu pedido para retirada no balcão. Diga o que você quer, "
    'por exemplo: "quero um açaí 500ml com granola", ou peça o *cardápio*.\n'
    "Se preferir falar com uma pessoa, é só pedir."
)
NAO_TEXTO = "Por enquanto só consigo entender mensagens de texto. Pode escrever seu pedido?"
MENSAGEM_LONGA = "Sua mensagem ficou longa demais. Pode mandar o pedido de forma mais curta?"
INSTABILIDADE = "Estou com instabilidade no momento, já chamei um atendente para te ajudar."
HUMANO = "Tudo bem! Já avisei um atendente, em instantes ele fala com você."
RATE_LIMIT = "Você enviou muitas mensagens em pouco tempo. Aguarde alguns minutos e tente de novo."
LIMITE_COMANDAS = (
    "Você já tem pedidos em aberto aguardando atendimento. "
    "Para fazer mais um, fale com o atendente no balcão."
)
CONFIRMAR_SEM_RASCUNHO = "Não entendi o que confirmar. Diga o que você quer pedir."
RASCUNHO_EXPIRADO = "Seu pedido expirou por falta de confirmação. Pode me dizer o pedido de novo?"
PEDIDO_CANCELADO = "Pedido cancelado. Quando quiser, é só mandar um novo pedido."
NAO_ENTENDI = "Não consegui entender seu pedido."
ERRO_TENTAR_DE_NOVO = "Tive um problema ao registrar seu pedido. Pode tentar de novo?"
PEDIDO_INVALIDO_AGORA = (
    "Algum item do seu pedido não está mais disponível. Pode me dizer o pedido de novo?"
)
CARDAPIO_VAZIO = "O cardápio está indisponível no momento. Um atendente vai te ajudar."


def pergunta_confirmacao(resumo: str) -> str:
    return (
        f"{resumo}\n\nPosso confirmar o pedido? "
        "Responda *sim* para confirmar ou *não* para cancelar."
    )


def pedido_confirmado(comanda_id: int, total: str) -> str:
    return (
        f"Pedido confirmado! ✅ Comanda nº {comanda_id}, total R$ {total}.\n"
        "É para retirada no balcão, o pagamento é feito no caixa."
    )


def preco_mudou(resumo: str) -> str:
    return (
        "Os preços mudaram desde o resumo anterior. Segue o valor atualizado:\n\n"
        f"{resumo}\n\nResponda *sim* para confirmar com o novo valor ou *não* para cancelar."
    )


def nao_entendi_com_problemas(problemas: tuple[str, ...], duvida: str | None) -> str:
    linhas = [NAO_ENTENDI]
    linhas.extend(f"- {p}" for p in problemas)
    if duvida:
        linhas.append(duvida)
    return "\n".join(linhas)
