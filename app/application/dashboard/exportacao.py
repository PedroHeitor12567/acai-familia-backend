"""Exportação do dashboard: reaproveita os casos de uso de leitura e entrega tabelas neutras."""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from app.application.dashboard.estoque_critico import ObterEstoqueCritico
from app.application.dashboard.fluxo_caixa import ObterFluxoCaixa
from app.application.dashboard.mais_vendidos import ObterMaisVendidos
from app.application.dashboard.ports import DashboardQueries
from app.application.dashboard.serie_vendas import ObterSerieVendas
from app.application.dashboard.vendas_por_forma import ObterVendasPorForma
from app.application.dashboard.vendas_por_hora import ObterVendasPorHora
from app.application.shared.permissoes import exigir_gestor
from app.domain.caixa.entities import FormaPagamento
from app.domain.dashboard.modelos import NivelEstoque, OrdenarPor
from app.domain.dashboard.periodo import Agrupamento, Periodo
from app.domain.dashboard.relatorio import Coluna, Relatorio, Secao, TipoColuna
from app.domain.usuarios.entities import Usuario

ZERO = Decimal("0.00")
TODOS = 100_000

ROTULO_FORMA = {
    FormaPagamento.DINHEIRO: "Dinheiro",
    FormaPagamento.PIX: "Pix",
    FormaPagamento.CARTAO_DEBITO: "Cartão de débito",
    FormaPagamento.CARTAO_CREDITO: "Cartão de crédito",
}
ROTULO_NIVEL = {NivelEstoque.ZERADO: "Zerado", NivelEstoque.CRITICO: "Crítico"}

T = TipoColuna


class TipoRelatorio(StrEnum):
    VENDAS = "vendas"
    MAIS_VENDIDOS = "mais-vendidos"
    FORMAS_PAGAMENTO = "formas-pagamento"
    VENDAS_POR_HORA = "vendas-por-hora"
    ESTOQUE_CRITICO = "estoque-critico"
    FLUXO_CAIXA = "fluxo-caixa"


def _sub(p: Periodo) -> str:
    return f"Período: {p.de:%d/%m/%Y} a {p.ate:%d/%m/%Y}"


def _arquivo(base: str, p: Periodo) -> str:
    return f"{base}_{p.de.isoformat()}_{p.ate.isoformat()}"


class ExportarRelatorio:
    """Monta o relatório pedido chamando os mesmos casos de uso das telas, então as regras de
    período, agrupamento e permissão (gestor) são exatamente as do dashboard."""

    def __init__(self, queries: DashboardQueries) -> None:
        self._serie = ObterSerieVendas(queries)
        self._mais_vendidos = ObterMaisVendidos(queries)
        self._formas = ObterVendasPorForma(queries)
        self._horas = ObterVendasPorHora(queries)
        self._estoque = ObterEstoqueCritico(queries)
        self._fluxo = ObterFluxoCaixa(queries)

    async def executar(
        self,
        ator: Usuario,
        tipo: TipoRelatorio,
        de: date | None,
        ate: date | None,
        hoje: date,
        agrupamento: Agrupamento = Agrupamento.DIA,
        limite: int = 10,
        ordenar_por: OrdenarPor = OrdenarPor.QUANTIDADE,
        nivel: NivelEstoque | None = None,
        incluir_projecao: bool = False,
    ) -> Relatorio:
        exigir_gestor(ator)
        match tipo:
            case TipoRelatorio.VENDAS:
                return await self._vendas(ator, de, ate, hoje, agrupamento)
            case TipoRelatorio.MAIS_VENDIDOS:
                return await self._produtos(ator, de, ate, hoje, limite, ordenar_por)
            case TipoRelatorio.FORMAS_PAGAMENTO:
                return await self._formas_pagamento(ator, de, ate, hoje)
            case TipoRelatorio.VENDAS_POR_HORA:
                return await self._por_hora(ator, de, ate, hoje)
            case TipoRelatorio.ESTOQUE_CRITICO:
                return await self._estoque_critico(ator, nivel)
            case TipoRelatorio.FLUXO_CAIXA:
                return await self._fluxo_caixa(ator, de, ate, hoje, agrupamento, incluir_projecao)

    async def _vendas(
        self, ator: Usuario, de: date | None, ate: date | None, hoje: date, agrup: Agrupamento
    ) -> Relatorio:
        periodo, pontos = await self._serie.executar(ator, de, ate, hoje, agrup)
        secao = Secao(
            "Vendas",
            [
                Coluna("De", T.DATA),
                Coluna("Até", T.DATA),
                Coluna("Comandas", T.INTEIRO),
                Coluna("Faturamento", T.DINHEIRO),
            ],
            [[p.inicio, p.fim, p.qtd_comandas, p.faturamento] for p in pontos],
            [
                "Total",
                None,
                sum(p.qtd_comandas for p in pontos),
                sum((p.faturamento for p in pontos), start=ZERO),
            ],
        )
        return Relatorio(
            f"Vendas por {agrup.value}", _arquivo("vendas", periodo), _sub(periodo), [secao]
        )

    async def _produtos(
        self,
        ator: Usuario,
        de: date | None,
        ate: date | None,
        hoje: date,
        limite: int,
        ordenar_por: OrdenarPor,
    ) -> Relatorio:
        periodo, itens = await self._mais_vendidos.executar(
            ator, de, ate, hoje, limite, ordenar_por
        )
        secao = Secao(
            "Produtos",
            [
                Coluna("Produto"),
                Coluna("Quantidade", T.INTEIRO),
                Coluna("Receita", T.DINHEIRO),
                Coluna("Participação (%)", T.PERCENTUAL),
            ],
            [[i.nome, i.quantidade, i.receita, i.participacao_pct] for i in itens],
        )
        return Relatorio(
            "Produtos mais vendidos", _arquivo("mais-vendidos", periodo), _sub(periodo), [secao]
        )

    async def _formas_pagamento(
        self, ator: Usuario, de: date | None, ate: date | None, hoje: date
    ) -> Relatorio:
        periodo, formas = await self._formas.executar(ator, de, ate, hoje)
        secao = Secao(
            "Formas de pagamento",
            [
                Coluna("Forma"),
                Coluna("Pagamentos", T.INTEIRO),
                Coluna("Valor", T.DINHEIRO),
                Coluna("Participação (%)", T.PERCENTUAL),
            ],
            [
                [ROTULO_FORMA[f.forma], f.qtd_pagamentos, f.valor, f.participacao_pct]
                for f in formas
            ],
            [
                "Total",
                sum(f.qtd_pagamentos for f in formas),
                sum((f.valor for f in formas), start=ZERO),
                None,
            ],
        )
        return Relatorio(
            "Vendas por forma de pagamento",
            _arquivo("formas-pagamento", periodo),
            _sub(periodo),
            [secao],
        )

    async def _por_hora(
        self, ator: Usuario, de: date | None, ate: date | None, hoje: date
    ) -> Relatorio:
        periodo, horas = await self._horas.executar(ator, de, ate, hoje)
        secao = Secao(
            "Horários",
            [Coluna("Hora"), Coluna("Comandas", T.INTEIRO), Coluna("Faturamento", T.DINHEIRO)],
            [[f"{h.hora:02d}h", h.qtd_comandas, h.faturamento] for h in horas],
            [
                "Total",
                sum(h.qtd_comandas for h in horas),
                sum((h.faturamento for h in horas), start=ZERO),
            ],
        )
        return Relatorio(
            "Vendas por hora", _arquivo("vendas-por-hora", periodo), _sub(periodo), [secao]
        )

    async def _estoque_critico(self, ator: Usuario, nivel: NivelEstoque | None) -> Relatorio:
        pagina = await self._estoque.executar(ator, nivel, TODOS, 0)
        secao = Secao(
            "Insumos",
            [
                Coluna("Insumo"),
                Coluna("Unidade"),
                Coluna("Estoque atual", T.DECIMAL),
                Coluna("Estoque mínimo", T.DECIMAL),
                Coluna("Déficit", T.DECIMAL),
                Coluna("Cobertura (%)", T.PERCENTUAL),
                Coluna("Situação"),
            ],
            [
                [
                    i.nome,
                    i.unidade,
                    i.estoque_atual,
                    i.estoque_minimo,
                    i.deficit,
                    i.cobertura_pct,
                    ROTULO_NIVEL[i.nivel],
                ]
                for i in pagina.itens
            ],
        )
        sub = f"Zerados: {pagina.total_zerados} | Críticos: {pagina.total_criticos}"
        return Relatorio("Estoque crítico", "estoque-critico", sub, [secao])

    async def _fluxo_caixa(
        self,
        ator: Usuario,
        de: date | None,
        ate: date | None,
        hoje: date,
        agrup: Agrupamento,
        incluir_projecao: bool,
    ) -> Relatorio:
        f = await self._fluxo.executar(ator, de, ate, hoje, agrup, incluir_projecao)
        t = f.totais
        secoes = [
            Secao(
                "Realizado",
                [
                    Coluna("De", T.DATA),
                    Coluna("Até", T.DATA),
                    Coluna("Vendas", T.DINHEIRO),
                    Coluna("Outras entradas", T.DINHEIRO),
                    Coluna("Saídas", T.DINHEIRO),
                    Coluna("Saldo do período", T.DINHEIRO),
                    Coluna("Saldo acumulado", T.DINHEIRO),
                ],
                [
                    [
                        p.inicio,
                        p.fim,
                        p.entradas_vendas,
                        p.entradas_outras,
                        p.saidas,
                        p.saldo_periodo,
                        p.saldo_acumulado,
                    ]
                    for p in f.realizado
                ],
                ["Total", None, t.entradas_vendas, t.entradas_outras, t.saidas, t.resultado, None],
            )
        ]
        if f.saidas_por_categoria:
            secoes.append(
                Secao(
                    "Saídas por categoria",
                    [
                        Coluna("Categoria"),
                        Coluna("Valor", T.DINHEIRO),
                        Coluna("Participação (%)", T.PERCENTUAL),
                    ],
                    [[s.categoria, s.valor, s.participacao_pct] for s in f.saidas_por_categoria],
                )
            )
        if f.projecao:
            secoes.append(
                Secao(
                    "Projeção (pendentes)",
                    [
                        Coluna("De", T.DATA),
                        Coluna("Até", T.DATA),
                        Coluna("A receber", T.DINHEIRO),
                        Coluna("A pagar", T.DINHEIRO),
                    ],
                    [[p.inicio, p.fim, p.a_receber, p.a_pagar] for p in f.projecao],
                )
            )
        return Relatorio(
            "Fluxo de caixa", _arquivo("fluxo-caixa", f.periodo), _sub(f.periodo), secoes
        )
