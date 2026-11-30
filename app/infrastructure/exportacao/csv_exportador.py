"""CSV pronto para o Excel em português: UTF-8 com BOM, `;` como separador e vírgula decimal."""

import csv
import io

from app.domain.dashboard.relatorio import Relatorio, TipoColuna
from app.infrastructure.exportacao.formatacao import formatar

_GATILHOS = ("=", "+", "-", "@", "\t", "\r")


def _seguro(texto: str) -> str:
    """Neutraliza fórmulas (`=`, `+`, `-`, `@`) em texto vindo do usuário (CSV injection)."""
    return "'" + texto if texto.startswith(_GATILHOS) else texto


def gerar_csv(relatorio: Relatorio) -> bytes:
    saida = io.StringIO(newline="")
    escritor = csv.writer(saida, delimiter=";", lineterminator="\r\n")
    escritor.writerow([relatorio.titulo])
    if relatorio.subtitulo:
        escritor.writerow([relatorio.subtitulo])
    for secao in relatorio.secoes:
        escritor.writerow([])
        if len(relatorio.secoes) > 1:
            escritor.writerow([secao.titulo])
        escritor.writerow([c.titulo for c in secao.colunas])
        for linha in [*secao.linhas, *([secao.totais] if secao.totais else [])]:
            celulas = [
                formatar(v, c.tipo, humano=False) for v, c in zip(linha, secao.colunas, strict=True)
            ]
            escritor.writerow(
                [
                    _seguro(t) if c.tipo is TipoColuna.TEXTO else t
                    for t, c in zip(celulas, secao.colunas, strict=True)
                ]
            )
    return b"\xef\xbb\xbf" + saida.getvalue().encode("utf-8")
