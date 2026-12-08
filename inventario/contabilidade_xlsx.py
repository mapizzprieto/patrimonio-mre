"""Relatório de contabilidade em planilha (.xlsx): resumo por conta, bens e movimentações.

Gerado em modo de escrita contínua (write_only) do openpyxl: o inventário da SERE tem dezenas de milhares de
bens, e o modo comum mantém todas as células em memória."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

NUM = '#,##0.00;[Red]-#,##0.00;"–"'
DATA = "dd/mm/yyyy"
NEGRITO = Font(bold=True)
CABECALHO = PatternFill("solid", fgColor="DBE4F0")
DEPR = Font(color="B42318")
DEPR_NEGRITO = Font(bold=True, color="B42318")

COLUNAS_VALOR = [("Saldo inicial", "saldo_inicial", "depr_inicial", False),
                 ("Incorporações", "incorporacoes", "depr_incorporada", False),
                 ("Transferências", "transferencias", "depr_transferencias", False),
                 ("Baixas", "baixas", "depr_baixada", True),
                 ("Baixas parciais", "reavaliacoes", "depr_reavaliacoes", True),
                 ("Depreciação do período", None, "depr_periodo", False),
                 ("Saldo final", "saldo_final", "depr_final", False)]


def _valor(l, campo, sai):
    """Valores da conta: saídas (baixas) com sinal negativo. Depreciação: negativa, saídas positivas."""
    v = getattr(l, campo)
    return float(-v if sai else v)


def _depr(l, campo, sai):
    v = getattr(l, campo)
    return float(v if sai else -v)


class _Aba:
    """Aba em escrita contínua, com formatação por célula apenas onde necessário."""

    def __init__(self, wb, titulo, larguras):
        self.ws = wb.create_sheet(titulo)
        for i, w in enumerate(larguras, 1):
            self.ws.column_dimensions[get_column_letter(i)].width = w
        self.linhas = 0
        self.colunas = 0

    def celula(self, valor, formato=None, fonte=None, fundo=None, quebra=False):
        c = WriteOnlyCell(self.ws, value=valor)
        if formato:
            c.number_format = formato
        if fonte:
            c.font = fonte
        if fundo:
            c.fill = fundo
        if quebra:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        return c

    def linha(self, valores):
        out = []
        for x in valores:
            if isinstance(x, Cell):
                out.append(x)
            elif isinstance(x, float):
                out.append(self.celula(x, NUM))
            elif hasattr(x, "year"):
                out.append(self.celula(x, DATA))
            else:
                out.append(x)
        self.ws.append(out)
        self.linhas += 1
        self.colunas = max(self.colunas, len(out))

    def cabecalho(self, titulos):
        self.linha([self.celula(t, fonte=NEGRITO, fundo=CABECALHO, quebra=True) for t in titulos])

    def filtro(self, primeira=1):
        if self.linhas >= primeira:
            self.ws.auto_filter.ref = f"A{primeira}:{get_column_letter(self.colunas)}{self.linhas}"


def gerar(rel, titulo, subtitulo, vinculos_qs, por_posto, postos=None, com_bens=True):
    """Com `com_bens`, `rel` precisa ter sido calculado com detalhe=True. `postos`: resumo dos postos (EFNY)."""
    wb = Workbook(write_only=True)
    periodo = f"Saldo inicial em {rel.inicio:%d/%m/%Y} (início do dia) · saldo final em {rel.fim:%d/%m/%Y}"

    # 1. Conta × Depreciação
    a = _Aba(wb, "Conta x Depreciação", [12, 48] + [16] * len(COLUNAS_VALOR))
    a.ws.freeze_panes = "C6"
    a.linha([a.celula(titulo, fonte=Font(bold=True, size=13))])
    a.linha([subtitulo])
    a.linha([periodo])
    a.linha([])
    a.cabecalho(["Conta", "Descrição"] + [c[0] for c in COLUNAS_VALOR])
    for l in rel.linhas:
        a.linha([a.celula(l.conta.codigo, fonte=NEGRITO), f"{l.conta.descricao} ({l.bens_ativos} ativos)"]
                + [_valor(l, campo, sai) if campo else None for _, campo, _, sai in COLUNAS_VALOR])
        a.linha([None, a.celula("Depreciação", fonte=DEPR)]
                + [a.celula(_depr(l, dcampo, sai), NUM, DEPR) for _, _, dcampo, sai in COLUNAS_VALOR])
    if rel.linhas:
        a.linha([None, a.celula("Total das contas", fonte=NEGRITO)]
                + [a.celula(float(-rel.total(campo) if sai else rel.total(campo)), NUM, NEGRITO) if campo else None
                   for _, campo, _, sai in COLUNAS_VALOR])
        a.linha([None, a.celula("Total da depreciação", fonte=NEGRITO)]
                + [a.celula(float(rel.total(d) if sai else -rel.total(d)), NUM, DEPR_NEGRITO)
                   for _, _, d, sai in COLUNAS_VALOR])

    # 2. Bens (um por linha, com valor e depreciação de cada coluna)
    if com_bens:
        _aba_bens(wb, rel, vinculos_qs, por_posto)

    _abas_finais(wb, rel, por_posto, postos)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _aba_bens(wb, rel, vinculos_qs, por_posto):
    b = _Aba(wb, "Bens", ([16] if por_posto else []) + [16, 8, 60, 12, 12, 11, 24] + [14] * 13)
    b.ws.freeze_panes = "E2" if por_posto else "D2"
    titulos = (["Posto"] if por_posto else []) + ["Inventário", "Nº", "Descrição", "Incorporação", "Aquisição",
                                                    "Conta", "Movimentações no período"]
    for nome, campo, _, _ in COLUNAS_VALOR:
        if campo:
            titulos.append(nome)
        titulos.append(f"{nome} – depreciação" if campo else nome)
    b.cabecalho(titulos)
    eventos = {}
    for m in rel.movimentos:
        eventos.setdefault(m.vinculo.pk, []).append(m.tipo)
    dados = {}
    for r in vinculos_qs.values_list("pk", "numero__inventario__posto__nome", "numero__inventario__nome",
                                     "numero__numero", "descricao", "data_incorporacao",
                                     "bem__data_incorporacao_original").iterator(chunk_size=5000):
        if r[0] in rel.detalhe:
            dados[r[0]] = r
    ordem = sorted(dados.values(), key=lambda r: (r[1], r[2], rel.detalhe[r[0]].conta.codigo, r[3]))
    for pk, posto, inv, numero, descricao, inc, aquis in ordem:
        l = rel.detalhe[pk]
        vals = ([posto] if por_posto else []) + [inv, numero, descricao, inc, aquis, l.conta.codigo,
                                                 ", ".join(eventos.get(pk, []))]
        for _, campo, dcampo, sai in COLUNAS_VALOR:
            # zeros ficam em branco: a maior parte dos bens não tem movimentação, e cada célula escrita custa
            if campo:
                vals.append(_valor(l, campo, sai) or None)
            vals.append(_depr(l, dcampo, sai) or None)
        b.linha(vals)
    b.filtro()


def _abas_finais(wb, rel, por_posto, postos):
    # 3. Movimentações
    m_ = _Aba(wb, "Movimentações", [12, 30] + ([16] if por_posto else []) + [16, 8, 60, 11, 14, 14])
    m_.cabecalho(["Data", "Movimentação"] + (["Posto"] if por_posto else []) +
                 ["Inventário", "Nº", "Descrição", "Conta", "Valor", "Depreciação acumulada"])
    for m in rel.movimentos:
        v = m.vinculo
        m_.linha([m.data, m.tipo] + ([v.numero.inventario.posto.nome] if por_posto else []) + [
            v.numero.inventario.nome, v.numero.numero, v.descricao, v.bem.conta.codigo, float(m.valor),
            float(m.depreciacao)])
    m_.filtro()

    # 4. Postos (EFNY)
    if postos is not None:
        p_ = _Aba(wb, "Postos", [22, 20, 16, 40, 11, 16, 18, 14, 14, 16])
        p_.cabecalho(["Continente", "Posto", "País", "Inventários", "Bens ativos", f"Valor em {rel.fim:%d/%m/%Y}",
                      "Depreciação acumulada", "Última movimentação", "Tipo", "Inventário"])
        for x in postos:
            p, u = x["posto"], x["ultima"]
            p_.linha([p.continente or "", p.nome, p.pais,
                      ", ".join(f"{inv.nome} ({inv.moeda})" for inv in x["inventarios"]),
                      x["ativos"], float(x["saldo"]), float(-x["depr"]),
                      u and u["data"], u and u["tipo"], u and u["inventario"].nome])
        p_.filtro()
