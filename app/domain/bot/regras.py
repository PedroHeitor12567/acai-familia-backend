"""Regras puras do bot (sem I/O, sem framework).

A saída do modelo é **dado não confiável**: aqui ela é validada contra o cardápio ativo e
nenhum preço, total ou nome vem dela. Quem manda é o banco.
"""

import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.domain.bot.entidades import (
    AdicionalRascunho,
    CardapioAtivo,
    Conversa,
    EstadoConversa,
    Intencao,
    ItemRascunho,
    Rascunho,
    ResultadoInterpretacao,
)
from app.domain.bot.erros import InterpretacaoInvalida
from app.domain.comandas.regras import (
    MAX_CLIENTE_NOME,
    MAX_OBSERVACAO,
    MAX_QUANTIDADE_ITEM,
)

MAX_DUVIDA = 200
MAX_TEXTO_MENSAGEM = 1000
LIMITE_MENSAGEM_WHATSAPP = 3500  # a API aceita 4096; folga para o cabeçalho
MAX_PARTES_CARDAPIO = 3

_CAMPOS_RAIZ = {"intencao", "itens", "duvida"}
_CAMPOS_ITEM = {"produto_id", "tamanho_id", "quantidade", "adicionais", "observacao"}
_CAMPOS_ADICIONAL = {"adicional_id", "quantidade"}
_CENTAVOS = Decimal("0.01")


# --- texto ---------------------------------------------------------------------------------


def limpar_texto(texto: str) -> str:
    """Troca caracteres de controle/formatação por espaço e normaliza os espaços."""
    sem_controle = "".join(
        " " if unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"} else c for c in texto
    )
    return " ".join(sem_controle.split())


def formatar_dinheiro(valor: Decimal) -> str:
    return f"{valor.quantize(_CENTAVOS):.2f}".replace(".", ",")


def mascarar_wa_id(wa_id: str) -> str:
    """`5511987651234` -> `+55 •• •••••-1234`. Nunca devolve o número completo."""
    digitos = "".join(c for c in wa_id if c.isdigit())
    if len(digitos) < 6:
        return "••••"
    if wa_id.endswith("@lid"):  # identificador oculto, não é telefone
        return f"WhatsApp ••••{digitos[-4:]}"
    return f"+{digitos[:2]} •• •••••-{digitos[-4:]}"


def normalizar_nome_cliente(nome_perfil: str | None, wa_id: str) -> str:
    """Nome do perfil do WhatsApp (escolhido pelo cliente, logo não confiável)."""
    limpo = limpar_texto(nome_perfil)[:MAX_CLIENTE_NOME].strip() if nome_perfil else ""
    if limpo:
        return limpo
    digitos = "".join(c for c in wa_id if c.isdigit())
    return f"Cliente WhatsApp ••{digitos[-4:]}"


# --- validação do JSON do modelo ------------------------------------------------------------


def _inteiro(valor: Any) -> int | None:
    if isinstance(valor, int) and not isinstance(valor, bool):
        return valor
    return None


def validar_interpretacao(
    bruto: Any, cardapio: CardapioAtivo, max_itens: int = 20
) -> ResultadoInterpretacao:
    """Estrutura inválida (`InterpretacaoInvalida`) é falha do interpretador; já item com id
    inexistente/inativo/sem preço vira `problemas` para o bot perguntar ao cliente."""
    if not isinstance(bruto, dict) or not set(bruto) <= _CAMPOS_RAIZ:
        raise InterpretacaoInvalida("estrutura")
    try:
        intencao = Intencao(str(bruto.get("intencao")))
    except ValueError as erro:
        raise InterpretacaoInvalida("intencao") from erro

    duvida_bruta = bruto.get("duvida")
    if duvida_bruta is not None and not isinstance(duvida_bruta, str):
        raise InterpretacaoInvalida("duvida")
    duvida = (limpar_texto(duvida_bruta)[:MAX_DUVIDA] if duvida_bruta else "") or None

    itens_brutos = bruto.get("itens", [])
    if not isinstance(itens_brutos, list):
        raise InterpretacaoInvalida("itens")
    if intencao is not Intencao.PEDIDO:
        return ResultadoInterpretacao(intencao, duvida=duvida)

    if len(itens_brutos) > max_itens:
        return ResultadoInterpretacao(
            intencao, problemas=(f"O máximo é {max_itens} itens por pedido.",), duvida=duvida
        )

    itens: list[ItemRascunho] = []
    problemas: list[str] = []
    for posicao, bruto_item in enumerate(itens_brutos, start=1):
        item, motivo = _validar_item(bruto_item, cardapio)
        if item is not None:
            itens.append(item)
        else:
            problemas.append(f"Item {posicao}: {motivo}")
    if not itens_brutos and not duvida:
        problemas.append("Não identifiquei nenhum item no seu pedido.")
    return ResultadoInterpretacao(intencao, tuple(itens), tuple(problemas), duvida)


def _validar_item(bruto: Any, cardapio: CardapioAtivo) -> tuple[ItemRascunho | None, str]:
    if not isinstance(bruto, dict) or not set(bruto) <= _CAMPOS_ITEM:
        raise InterpretacaoInvalida("item")
    produto_id = _inteiro(bruto.get("produto_id"))
    tamanho_id = _inteiro(bruto.get("tamanho_id"))
    quantidade = _inteiro(bruto.get("quantidade", 1))
    if produto_id is None or tamanho_id is None or quantidade is None:
        raise InterpretacaoInvalida("item_tipos")

    produto = cardapio.produto(produto_id)
    if produto is None:
        return None, "produto não encontrado no cardápio."
    if cardapio.tamanho(tamanho_id) is None:
        return None, "tamanho não encontrado."
    if tamanho_id not in produto.precos:
        return None, f"não tenho {produto.nome} nesse tamanho."
    if not 1 <= quantidade <= MAX_QUANTIDADE_ITEM:
        return None, f"a quantidade deve ser de 1 a {MAX_QUANTIDADE_ITEM}."

    observacao_bruta = bruto.get("observacao")
    if observacao_bruta is not None and not isinstance(observacao_bruta, str):
        raise InterpretacaoInvalida("observacao")
    observacao = limpar_texto(observacao_bruta) if observacao_bruta else ""
    if len(observacao) > MAX_OBSERVACAO:
        return None, f"a observação passou de {MAX_OBSERVACAO} caracteres."

    adicionais_brutos = bruto.get("adicionais", [])
    if not isinstance(adicionais_brutos, list):
        raise InterpretacaoInvalida("adicionais")
    adicionais: list[AdicionalRascunho] = []
    vistos: set[int] = set()
    for bruto_adicional in adicionais_brutos:
        if not isinstance(bruto_adicional, dict) or not set(bruto_adicional) <= _CAMPOS_ADICIONAL:
            raise InterpretacaoInvalida("adicional")
        adicional_id = _inteiro(bruto_adicional.get("adicional_id"))
        qtd = _inteiro(bruto_adicional.get("quantidade", 1))
        if adicional_id is None or qtd is None:
            raise InterpretacaoInvalida("adicional_tipos")
        if cardapio.adicional(adicional_id) is None:
            return None, "adicional não encontrado."
        if adicional_id in vistos:
            return None, "o mesmo adicional apareceu mais de uma vez."
        if not 1 <= qtd <= MAX_QUANTIDADE_ITEM:
            return None, f"a quantidade do adicional deve ser de 1 a {MAX_QUANTIDADE_ITEM}."
        vistos.add(adicional_id)
        adicionais.append(AdicionalRascunho(adicional_id, qtd))
    return (
        ItemRascunho(produto_id, tamanho_id, quantidade, tuple(adicionais), observacao or None),
        "",
    )


# --- resumo e total (sempre calculados do cardápio do banco) ---------------------------------


def total_do_rascunho(itens: Sequence[ItemRascunho], cardapio: CardapioAtivo) -> Decimal:
    total = Decimal("0.00")
    for item in itens:
        produto = cardapio.produto(item.produto_id)
        if produto is None or item.tamanho_id not in produto.precos:
            raise ValueError("item fora do cardápio ativo")
        extras = Decimal("0.00")
        for adicional in item.adicionais:
            ativo = cardapio.adicional(adicional.adicional_id)
            if ativo is None:
                raise ValueError("adicional fora do cardápio ativo")
            extras += ativo.preco * adicional.quantidade
        total += (produto.precos[item.tamanho_id] + extras) * item.quantidade
    return total


def montar_resumo(itens: Sequence[ItemRascunho], cardapio: CardapioAtivo) -> tuple[str, Decimal]:
    """Texto do pedido e total, ambos do banco. O texto livre do cliente só aparece como
    observação já limpa."""
    linhas = ["*Seu pedido:*"]
    for item in itens:
        produto, tamanho = cardapio.produto(item.produto_id), cardapio.tamanho(item.tamanho_id)
        if produto is None or tamanho is None:
            raise ValueError("item fora do cardápio ativo")
        linha = f"{item.quantidade}x {produto.nome} {tamanho.nome}"
        extras = []
        for adicional in item.adicionais:
            ativo = cardapio.adicional(adicional.adicional_id)
            if ativo is None:
                raise ValueError("adicional fora do cardápio ativo")
            extras.append(
                ativo.nome if adicional.quantidade == 1 else f"{adicional.quantidade}x {ativo.nome}"
            )
        if extras:
            linha += " + " + ", ".join(extras)
        if item.observacao:
            linha += f" (obs: {item.observacao})"
        linhas.append(linha)
    total = total_do_rascunho(itens, cardapio)
    linhas.append(f"*Total: R$ {formatar_dinheiro(total)}*")
    return "\n".join(linhas), total


def texto_cardapio(cardapio: CardapioAtivo) -> list[str]:
    """Cardápio ativo por categoria, com preços do banco, em até 3 mensagens."""
    por_categoria: dict[str, list[str]] = {}
    for produto in cardapio.produtos:
        precos = [
            f"{t.nome} R$ {formatar_dinheiro(produto.precos[t.id])}"
            for t in cardapio.tamanhos
            if t.id in produto.precos
        ]
        if precos:
            por_categoria.setdefault(produto.categoria, []).append(
                f"• {produto.nome}: " + " | ".join(precos)
            )
    blocos = [f"*{cat}*\n" + "\n".join(linhas) for cat, linhas in por_categoria.items()]
    if cardapio.adicionais:
        extras = ", ".join(
            f"{a.nome} (R$ {formatar_dinheiro(a.preco)})" for a in cardapio.adicionais
        )
        blocos.append(f"*Adicionais*\n{extras}")
    if not blocos:
        return []

    partes: list[str] = []
    atual = ""
    for bloco in blocos:
        if atual and len(atual) + len(bloco) + 2 > LIMITE_MENSAGEM_WHATSAPP:
            partes.append(atual)
            atual = bloco
        else:
            atual = f"{atual}\n\n{bloco}" if atual else bloco
    partes.append(atual)
    return [p[:LIMITE_MENSAGEM_WHATSAPP] for p in partes[:MAX_PARTES_CARDAPIO]]


# --- conversa -------------------------------------------------------------------------------


def rascunho_expirado(conversa: Conversa, agora: datetime) -> bool:
    """Há rascunho, mas o prazo de confirmação já passou."""
    return conversa.rascunho is not None and (
        conversa.expira_em is None or conversa.expira_em <= agora
    )


def humano_vigente(conversa: Conversa, agora: datetime) -> bool:
    """`humano` silencia o bot até `expira_em`; depois disso a conversa volta ao normal."""
    return (
        conversa.estado is EstadoConversa.HUMANO
        and conversa.expira_em is not None
        and conversa.expira_em > agora
    )


def rascunho_para_dict(rascunho: Rascunho) -> dict[str, Any]:
    return {
        "total": str(rascunho.total),
        "itens": [
            {
                "produto_id": i.produto_id,
                "tamanho_id": i.tamanho_id,
                "quantidade": i.quantidade,
                "observacao": i.observacao,
                "adicionais": [
                    {"adicional_id": a.adicional_id, "quantidade": a.quantidade}
                    for a in i.adicionais
                ],
            }
            for i in rascunho.itens
        ],
    }


def rascunho_de_dict(dados: Mapping[str, Any]) -> Rascunho:
    return Rascunho(
        itens=tuple(
            ItemRascunho(
                produto_id=int(i["produto_id"]),
                tamanho_id=int(i["tamanho_id"]),
                quantidade=int(i["quantidade"]),
                observacao=i.get("observacao"),
                adicionais=tuple(
                    AdicionalRascunho(int(a["adicional_id"]), int(a["quantidade"]))
                    for a in i.get("adicionais", [])
                ),
            )
            for i in dados["itens"]
        ),
        total=Decimal(str(dados["total"])),
    )
