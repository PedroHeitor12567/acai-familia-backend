"""Contadores de eventos de negócio sem acoplar a aplicação ao Prometheus.

A infraestrutura liga um destino (`configurar`) na inicialização; sem destino, `contar` é um
no-op (testes unitários, scripts). Rótulos de baixa cardinalidade apenas: nunca id, e-mail ou
número.
"""

from collections.abc import Callable

_destino: Callable[[str, dict[str, str]], None] | None = None


def configurar(destino: Callable[[str, dict[str, str]], None] | None) -> None:
    global _destino
    _destino = destino


def contar(nome: str, **rotulos: str) -> None:
    if _destino is not None:
        _destino(nome, rotulos)
