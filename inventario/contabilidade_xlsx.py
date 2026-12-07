"""Relatório de contabilidade em planilha (.xlsx): resumo por conta, bens e movimentações."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import contabilidade as ct

NUM = '#,##0.00;[Red]-#,##0.00;"–"'
NEGRITO = Font(bold=True)
CABECALHO = PatternFill("solid", fgColor="DBE4F0")
DEPR = Font(color="B42318")

COLUNAS_VALOR = [("Saldo inicial", "saldo_inicial", "depr_inicial", False),
                 ("Incorporações", "incorporacoes", "depr_incorporada", False),
                 ("Transferências", "transferencias", "depr_transferencias", False),
                 ("Baixas", "baixas", "depr_baixada", True),
                 ("Baixas parciais", "reavaliacoes", "depr_reavaliacoes", True),
                 ("Depreciação do período", None, "depr_periodo", False),
                 ("Saldo final", "saldo_final", "depr_final", False)]


def _valor(l, campo, sai):
    """Valores da conta: saídas (baixas) com sinal negativo. Depreciação: negativa, saídas positivas."""
    if campo is None:
        return None
    v = getattr(l, campo)
    return float(-v if sai else v)


def _depr(l, campo, sai):
    v = getattr(l, campo)
    return float(v if sai else -v)


def _cabecalho(ws, titulos, linha):
    for i, t in enumerate(titulos, 1):
        c = ws.cell(linha, i, t)
        c.font, c.fill = NEGRITO, CABECALHO
        c.alignment = Alignment(wrap_text=True, vertical="top")


def _larguras(ws, larguras):
    for i, w in enumerate(larguras, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def gerar(rel, titulo, subtitulo, vinculos_qs, por_posto, postos=None):
    """`postos`: linhas do resumo dos postos (só no EFNY)."""
    wb = Workbook()
    periodo = f"Saldo inicial em {rel.inicio:%d/%m/%Y} (início do dia) · saldo final em {rel.fim:%d/%m/%Y}"

    # 1. Conta × Depreciação
    ws = wb.active
    ws.title = "Conta x Depreciação"
    ws["A1"], ws["A2"], ws["A3"] = titulo, subtitulo, periodo
    ws["A1"].font = Font(bold=True, size=13)
    _cabecalho(ws, ["Conta", "Descrição"] + [c[0] for c in COLUNAS_VALOR], 5)
    r = 6
    for l in rel.linhas:
        ws.cell(r, 1, l.conta.codigo).font = NEGRITO
        ws.cell(r, 2, f"{l.conta.descricao} ({l.bens_ativos} ativos)")
        for j, (_, campo, _, sai) in enumerate(COLUNAS_VALOR, 3):
            if campo:
                ws.cell(r, j, _valor(l, campo, sai)).number_format = NUM
        ws.cell(r + 1, 2, "Depreciação").font = DEPR
        for j, (_, _, campo, sai) in enumerate(COLUNAS_VALOR, 3):
            c = ws.cell(r + 1, j, _depr(l, campo, sai))
            c.number_format, c.font = NUM, DEPR
        r += 2
    if rel.linhas:
        ws.cell(r, 2, "Total das contas").font = NEGRITO
        ws.cell(r + 1, 2, "Total da depreciação").font = NEGRITO
        for j, (_, campo, dcampo, sai) in enumerate(COLUNAS_VALOR, 3):
            if campo:
                c = ws.cell(r, j, float(-rel.total(campo) if sai else rel.total(campo)))
                c.number_format, c.font = NUM, NEGRITO
            c = ws.cell(r + 1, j, float(rel.total(dcampo) if sai else -rel.total(dcampo)))
            c.number_format, c.font = NUM, Font(bold=True, color="B42318")
    ws.freeze_panes = "C6"
    _larguras(ws, [12, 48] + [16] * len(COLUNAS_VALOR))

    # 2. Bens (um por linha, com valor e depreciação de cada coluna)
    wb_b = wb.create_sheet("Bens")
    detalhe = ct.relatorio(vinculos_qs, rel.inicio, rel.fim, agrupar=lambda v: v.pk)
    vinc = {v.pk: v for v in vinculos_qs.filter(pk__in=detalhe.grupos.keys())
            .select_related("numero__inventario__posto", "bem__conta")}
    eventos = {}
    for m in detalhe.movimentos:
        eventos.setdefault(m.vinculo.pk, []).append(m.tipo)
    titulos = (["Posto"] if por_posto else []) + ["Inventário", "Nº", "Descrição", "Incorporação", "Aquisição",
                                                    "Conta", "Movimentações no período"]
    for nome, campo, dcampo, _ in COLUNAS_VALOR:
        if campo:
            titulos.append(nome)
        titulos.append(f"{nome} – depreciação" if campo else nome)
    _cabecalho(wb_b, titulos, 1)
    linhas = []
    for pk, ls in detalhe.grupos.items():
        if ls:
            linhas.append((vinc[pk], ls[0]))
    linhas.sort(key=lambda x: (x[0].numero.inventario.posto.nome, x[0].numero.inventario.nome,
                               x[1].conta.codigo, x[0].numero.numero))
    for i, (v, l) in enumerate(linhas, 2):
        vals = ([v.numero.inventario.posto.nome] if por_posto else []) + [
            v.numero.inventario.nome, v.numero.numero, v.descricao, v.data_incorporacao,
            v.bem.data_incorporacao_original, l.conta.codigo, ", ".join(eventos.get(v.pk, []))]
        for nome, campo, dcampo, sai in COLUNAS_VALOR:
            if campo:
                vals.append(_valor(l, campo, sai))
            vals.append(_depr(l, dcampo, sai))
        for j, x in enumerate(vals, 1):
            c = wb_b.cell(i, j, x)
            if isinstance(x, float):
                c.number_format = NUM
            elif hasattr(x, "year"):
                c.number_format = "dd/mm/yyyy"
    wb_b.freeze_panes = wb_b.cell(2, 4 if por_posto else 3)
    wb_b.auto_filter.ref = wb_b.dimensions
    _larguras(wb_b, ([16] if por_posto else []) + [16, 8, 60, 12, 12, 11, 24] + [14] * 13)

    # 3. Movimentações
    wm = wb.create_sheet("Movimentações")
    _cabecalho(wm, ["Data", "Movimentação"] + (["Posto"] if por_posto else []) +
               ["Inventário", "Nº", "Descrição", "Conta", "Valor", "Depreciação acumulada"], 1)
    for i, m in enumerate(rel.movimentos, 2):
        v = m.vinculo
        vals = [m.data, m.tipo] + ([v.numero.inventario.posto.nome] if por_posto else []) + [
            v.numero.inventario.nome, v.numero.numero, v.descricao, v.bem.conta.codigo, float(m.valor),
            float(m.depreciacao)]
        for j, x in enumerate(vals, 1):
            c = wm.cell(i, j, x)
            c.number_format = "dd/mm/yyyy" if j == 1 else (NUM if isinstance(x, float) else c.number_format)
    wm.auto_filter.ref = wm.dimensions
    _larguras(wm, [12, 30] + ([16] if por_posto else []) + [16, 8, 60, 11, 14, 14])

    # 4. Postos (EFNY)
    if postos is not None:
        wp = wb.create_sheet("Postos")
        _cabecalho(wp, ["Continente", "Posto", "País", "Inventários", "Bens ativos", f"Valor em {rel.fim:%d/%m/%Y}",
                        "Depreciação acumulada", "Última movimentação", "Tipo", "Inventário"], 1)
        for i, x in enumerate(postos, 2):
            p, u = x["posto"], x["ultima"]
            vals = [p.continente or "", p.nome, p.pais, ", ".join(f"{inv.nome} ({inv.moeda})" for inv in x["inventarios"]),
                    x["ativos"], float(x["saldo"]), float(-x["depr"]),
                    u and u["data"], u and u["tipo"], u and u["inventario"].nome]
            for j, val in enumerate(vals, 1):
                c = wp.cell(i, j, val)
                if j in (6, 7):
                    c.number_format = NUM
                elif j == 8:
                    c.number_format = "dd/mm/yyyy"
        wp.auto_filter.ref = wp.dimensions
        _larguras(wp, [22, 20, 16, 40, 11, 16, 18, 14, 14, 16])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
