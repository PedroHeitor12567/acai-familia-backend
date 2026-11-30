"""PDF simples e legível (fpdf2, fontes embutidas): título, período e uma tabela por seção."""

from datetime import datetime

from fpdf import FPDF
from fpdf.enums import Align, XPos, YPos
from fpdf.fonts import FontFace

from app.domain.dashboard.relatorio import Relatorio, Secao, TipoColuna
from app.infrastructure.exportacao.formatacao import formatar

MARCA = "Açaí Família"
ROXO = (88, 28, 135)
_ESQUERDA = (TipoColuna.TEXTO, TipoColuna.DATA)
_CABECALHO = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=ROXO)
_TOTAL = FontFace(emphasis="BOLD", fill_color=(235, 235, 235))


def _latin1(texto: str) -> str:
    """As fontes padrão do PDF só têm Latin-1: troca o que não cabe (ex.: emoji) por `?`."""
    return texto.encode("latin-1", "replace").decode("latin-1")


class _Pdf(FPDF):
    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", size=8)
        self.set_text_color(120)
        self.cell(0, 6, f"Página {self.page_no()}/{{nb}}", align=Align.R)


def _linha(pdf: _Pdf, texto: str, altura: float = 6) -> None:
    pdf.cell(0, altura, _latin1(texto), new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _tabela(pdf: _Pdf, secao: Secao) -> None:
    cols = secao.colunas
    pdf.set_font("Helvetica", size=9)
    pdf.set_text_color(0)
    with pdf.table(
        col_widths=tuple(2.0 if c.tipo is TipoColuna.TEXTO else 1.0 for c in cols),
        text_align=tuple(Align.L if c.tipo in _ESQUERDA else Align.R for c in cols),
        headings_style=_CABECALHO,
        line_height=6,
    ) as tabela:
        # a primeira linha é o cabeçalho
        cab = tabela.row()
        for c in cols:
            cab.cell(_latin1(c.titulo))
        for valores in secao.linhas:
            tr = tabela.row()
            for valor, c in zip(valores, cols, strict=True):
                tr.cell(_latin1(formatar(valor, c.tipo, humano=True)))
        if secao.totais:
            tr = tabela.row()
            for valor, c in zip(secao.totais, cols, strict=True):
                tr.cell(_latin1(formatar(valor, c.tipo, humano=True)), style=_TOTAL)
    if not secao.linhas:
        pdf.set_font("Helvetica", "I", 9)
        _linha(pdf, "Sem dados no período.", 8)


def gerar_pdf(relatorio: Relatorio, *, gerado_em: datetime | None = None) -> bytes:
    colunas = max((len(s.colunas) for s in relatorio.secoes), default=0)
    pdf = _Pdf(orientation="L" if colunas > 5 else "P", unit="mm", format="A4")
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_title(_latin1(relatorio.titulo))
    pdf.set_creator(_latin1(MARCA))
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(*ROXO)
    _linha(pdf, MARCA)
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(0)
    _linha(pdf, relatorio.titulo, 9)
    pdf.set_font("Helvetica", size=10)
    pdf.set_text_color(90)
    if relatorio.subtitulo:
        _linha(pdf, relatorio.subtitulo)
    if gerado_em is not None:
        _linha(pdf, f"Gerado em {gerado_em:%d/%m/%Y %H:%M}")
    pdf.ln(3)

    for secao in relatorio.secoes:
        if len(relatorio.secoes) > 1:
            pdf.set_font("Helvetica", "B", 12)
            pdf.set_text_color(0)
            _linha(pdf, secao.titulo, 8)
        _tabela(pdf, secao)
        pdf.ln(5)
    return bytes(pdf.output())
