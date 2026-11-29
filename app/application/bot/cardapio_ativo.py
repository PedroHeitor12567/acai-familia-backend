"""Carrega o cardápio **ativo e com preço** do banco (o que o modelo pode escolher)."""

from app.application.cardapio.ports import FiltrosProduto
from app.application.unit_of_work import UnitOfWork
from app.domain.bot.entidades import (
    AdicionalAtivo,
    CardapioAtivo,
    ProdutoAtivo,
    TamanhoAtivo,
)

_PAGINA = 200
_MAX_REGISTROS = 2000  # trava de segurança; o cardápio de uma açaiteria tem dezenas


async def carregar_cardapio_ativo(uow: UnitOfWork) -> CardapioAtivo:
    cardapio = uow.cardapio
    categorias: dict[int, str] = {}
    offset = 0
    while offset < _MAX_REGISTROS:
        lote, total = await cardapio.listar_categorias(True, _PAGINA, offset)
        categorias.update({c.id_persistido: c.nome for c in lote})
        offset += _PAGINA
        if offset >= total:
            break

    tamanhos: list[TamanhoAtivo] = []
    offset = 0
    while offset < _MAX_REGISTROS:
        lote_t, total = await cardapio.listar_tamanhos(True, _PAGINA, offset)
        tamanhos.extend(TamanhoAtivo(t.id_persistido, t.nome) for t in lote_t)
        offset += _PAGINA
        if offset >= total:
            break
    ids_tamanhos = {t.id for t in tamanhos}

    adicionais: list[AdicionalAtivo] = []
    offset = 0
    while offset < _MAX_REGISTROS:
        lote_a, total = await cardapio.listar_adicionais(True, _PAGINA, offset)
        adicionais.extend(AdicionalAtivo(a.id_persistido, a.nome, a.preco) for a in lote_a)
        offset += _PAGINA
        if offset >= total:
            break

    produtos_brutos = []
    offset = 0
    while offset < _MAX_REGISTROS:
        lote_p, total = await cardapio.listar_produtos(FiltrosProduto(ativo=True), _PAGINA, offset)
        produtos_brutos.extend(lote_p)
        offset += _PAGINA
        if offset >= total:
            break

    precos = await cardapio.listar_precos([p.id_persistido for p in produtos_brutos])
    produtos: list[ProdutoAtivo] = []
    for produto in produtos_brutos:
        categoria = categorias.get(produto.categoria_id)
        if categoria is None:  # categoria inativa: o produto não é ofertado
            continue
        por_tamanho = {
            p.tamanho_id: p.preco
            for p in precos.get(produto.id_persistido, [])
            if p.tamanho_id in ids_tamanhos
        }
        if por_tamanho:
            produtos.append(
                ProdutoAtivo(produto.id_persistido, produto.nome, categoria, por_tamanho)
            )
    return CardapioAtivo(tuple(produtos), tuple(tamanhos), tuple(adicionais))
