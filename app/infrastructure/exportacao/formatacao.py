"""Formatação pt-BR de células, compartilhada pelos exportadores."""

from datetime import date
from decimal import Decimal

from app.domain.dashboard.relatorio import Celula, TipoColuna


def _decimal(v: Decimal, casas: int, milhar: bool) -> str:
    texto = f"{v:,.{casas}f}" if milhar else f"{v:.{casas}f}"
    return texto.replace(",", "\0").replace(".", ",").replace("\0", ".")


def formatar(valor: Celula, tipo: TipoColuna, *, humano: bool) -> str:
    """`humano` (PDF) usa `R$ 1.234,56`; senão (CSV) o número puro com vírgula decimal, que o
    Excel em português lê como número."""
    if valor is None:
        return ""
    if isinstance(valor, date):
        return f"{valor:%d/%m/%Y}"
    if isinstance(valor, str):
        return valor
    if tipo is TipoColuna.DINHEIRO:
        texto = _decimal(Decimal(valor), 2, humano)
        return f"R$ {texto}" if humano else texto
    if tipo is TipoColuna.PERCENTUAL:
        texto = _decimal(Decimal(valor), 1, humano)
        return f"{texto}%" if humano else texto
    if tipo is TipoColuna.DECIMAL:
        texto = _decimal(Decimal(valor), 3, humano)
        return texto.rstrip("0").rstrip(",") if "," in texto else texto
    return str(valor)
