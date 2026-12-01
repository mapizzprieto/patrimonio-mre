"""Relatório da verificação física em PDF, a partir do retrato gravado no encerramento."""
import unicodedata
from datetime import datetime
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

AZUL = colors.HexColor("#1f3b57")
CLARO = colors.HexColor("#eef3f8")

COLUNAS = {
    "1": [("Nº", "numero", 14), ("Descrição", "descricao", 95), ("Local", "local", 45), ("Estado", "estado", 20)],
    "2": [("Nº", "numero", 14), ("Descrição", "descricao", 80), ("Local", "local", 40), ("Resolução", "resolucao", 40)],
    "3": [("Nº", "numero", 14), ("Descrição", "descricao", 105), ("Último local", "local", 40), ("Conta", "conta", 15)],
    "4": [("Local", "local", 40), ("Descrição", "descricao", 80), ("Identificado / resolução", "_ident", 54)],
    "5": [("Nº", "numero", 14), ("Local desta leitura", "local", 45), ("Local da 1ª leitura", "duplicata_de_local", 45),
          ("Resolução", "resolucao", 70)],
    "6": [("Nº", "numero", 14), ("Descrição registrada", "descricao", 55), ("Encontrado", "observado", 50),
          ("Desfecho", "_desfecho", 55)],
    "7": [("Nº", "numero", 14), ("Local", "local", 40), ("Situação no inventário", "resultado", 40),
          ("Inventário da etiqueta", "inventario_etiqueta", 40), ("Resolução", "resolucao", 40)],
}


LIMITE_QUEBRA = 300  # acima disso, a lista sai em texto simples (uma linha por item), desenhada direto


class ListaLonga(Flowable):
    """Tabela de uma linha por item desenhada diretamente no canvas. Para listas com dezenas de milhares
    de itens (SERE), é dezenas de vezes mais rápida que Table/Paragraph. Quebra de página via split()."""

    ALT = 3.5 * mm

    def __init__(self, cabecalho, larguras, linhas):
        super().__init__()
        self.cab, self.larg, self.linhas = cabecalho, larguras, linhas

    def wrap(self, aw, ah):
        self.width = sum(self.larg)
        return self.width, self.ALT * (len(self.linhas) + 1)

    def split(self, aw, ah):
        cabem = int(ah // self.ALT) - 1
        if cabem < 1:
            return []
        if cabem >= len(self.linhas):
            return [self]
        return [ListaLonga(self.cab, self.larg, self.linhas[:cabem]),
                ListaLonga(self.cab, self.larg, self.linhas[cabem:])]

    def draw(self):
        c, alt = self.canv, self.ALT
        total = alt * (len(self.linhas) + 1)
        c.setFillColor(CLARO)
        c.rect(0, total - alt, self.width, alt, stroke=0, fill=1)
        c.setFillColor(colors.black)
        c.setStrokeColor(colors.lightgrey)
        c.setLineWidth(0.3)
        for i, linha in enumerate([self.cab] + self.linhas):
            y = total - alt * (i + 1)
            c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 7)
            x = 0
            for texto, w in zip(linha, self.larg):
                c.drawString(x + 1.2, y + 1.0 * mm, texto)
                x += w
            c.line(0, y, self.width, y)


def _cortar(texto, largura_mm):
    texto = unicodedata.normalize("NFC", str(texto))  # acentos decompostos não existem na fonte Helvetica
    maximo = max(4, int(largura_mm * 0.68))  # ~caracteres por mm em Helvetica 7 pt
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= maximo else texto[:maximo - 1] + "…"


def _valor(item, chave):
    if chave == "_ident":
        if item.get("identificado"):
            return f"Identificado como nº {item['identificado']} (nova etiqueta)"
        return item.get("resolucao") or "Incorporação pendente"
    if chave == "_desfecho":
        return " – ".join(x for x in (item.get("desfecho") or "Pendente", item.get("resolucao")) if x)
    if chave == "resolucao" and not item.get("resolvido"):
        return "Pendente"
    v = item.get(chave)
    return "" if v is None else str(v)


def gerar_pdf(verif):
    r = verif.relatorio
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=f"Verificação física – {r['inventario']}")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=15, textColor=AZUL, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=11.5, textColor=AZUL, spaceBefore=10, spaceAfter=4)
    txt = ParagraphStyle("t", parent=ss["Normal"], fontSize=9.5, leading=12)
    cel = ParagraphStyle("c", parent=ss["Normal"], fontSize=8, leading=9.6)
    cab = ParagraphStyle("cab", parent=cel, fontName="Helvetica-Bold")

    def data(iso):
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y")

    hist = [Paragraph("Relatório de verificação física de inventário", h1),
            Paragraph(f"<b>Inventário:</b> {escape(r['inventario'])} &nbsp; <b>Moeda:</b> {escape(r['moeda'])}", txt),
            Paragraph(f"<b>Período da verificação:</b> {data(r['aberta_em'])} a {data(r['encerrada_em'])}", txt),
            Spacer(1, 6)]

    resumo = [[Paragraph("Lista", cab), Paragraph("Itens", cab), Paragraph("Pendentes", cab)]]
    for n in "1234567":
        itens = r["listas"][n]
        pend = "" if n in "13" else str(sum(1 for i in itens if not i.get("resolvido")))
        resumo.append([Paragraph(f"{n}. {escape(r['titulos'][n])}", cel), str(len(itens)), pend])
    t = Table(resumo, colWidths=[110 * mm, 25 * mm, 25 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), CLARO), ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                           ("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    hist += [t]

    for n in "3427561":  # pendências primeiro; encontrados por último (lista mais longa)
        itens = r["listas"][n]
        hist.append(Paragraph(f"{n}. {escape(r['titulos'][n])} ({len(itens)})", h2))
        if not itens:
            hist.append(Paragraph("Nenhum item.", txt))
            continue
        cols = COLUNAS[n]
        longa = len(itens) > LIMITE_QUEBRA
        if longa:
            hist.append(ListaLonga([c[0] for c in cols], [c[2] * mm for c in cols],
                                   [[_cortar(_valor(it, c[1]), c[2]) for c in cols] for it in itens]))
            hist.append(Paragraph("Lista longa: uma linha por item, textos truncados. A versão completa está no sistema.", txt))
            continue
        else:
            linhas = [[Paragraph(c[0], cab) for c in cols]]
            linhas += [[Paragraph(escape(_valor(it, c[1])), cel) for c in cols] for it in itens]
        tb = Table(linhas, colWidths=[c[2] * mm for c in cols], repeatRows=1)
        tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), CLARO), ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                                ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        hist.append(tb)

    assin = [Spacer(1, 18), Paragraph("Assinaturas", h2),
             Paragraph("Declaramos que os bens relacionados foram verificados fisicamente conforme este relatório.", txt),
             Spacer(1, 22)]
    for s in r["signatarios"]:
        assin += [Paragraph("_" * 60, txt),
                  Paragraph(f"{escape(s['nome']) or '(nome)'} – {escape(s['funcao'])}", txt),
                  Paragraph("Data: ____/____/________", txt), Spacer(1, 18)]
    hist.append(KeepTogether(assin))

    def rodape(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.grey)
        canvas.drawString(14 * mm, 9 * mm, f"Verificação física – {r['inventario']} – encerrada em {data(r['encerrada_em'])}")
        canvas.drawRightString(A4[0] - 14 * mm, 9 * mm, f"página {doc_.page}")
        canvas.restoreState()

    doc.build(hist, onFirstPage=rodape, onLaterPages=rodape)
    return buf.getvalue()
