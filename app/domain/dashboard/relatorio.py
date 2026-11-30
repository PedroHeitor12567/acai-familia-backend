"""Relatório exportável: tabelas neutras (sem CSV, PDF ou framework) vindas do dashboard."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

Celula = str | int | Decimal | date | None


class TipoColuna(StrEnum):
    TEXTO = "texto"
    INTEIRO = "inteiro"
    DECIMAL = "decimal"
    DINHEIRO = "dinheiro"
    PERCENTUAL = "percentual"
    DATA = "data"


@dataclass(frozen=True)
class Coluna:
    titulo: str
    tipo: TipoColuna = TipoColuna.TEXTO


@dataclass(frozen=True)
class Secao:
    titulo: str
    colunas: list[Coluna]
    linhas: list[list[Celula]]
    totais: list[Celula] | None = None


@dataclass(frozen=True)
class Relatorio:
    titulo: str
    arquivo: str  # nome-base do arquivo, sem extensão
    subtitulo: str = ""
    secoes: list[Secao] = field(default_factory=list)
