"""Contabilidade patrimonial: saldo de cada conta e da depreciação associada, por período.

Regras (planilha de patrimônio da CPAT, confirmadas por Marino em 07/12/2026):

- O bem é ativo numa data D se foi incorporado até D e não foi baixado até D.
- A depreciação conta a partir da data de aquisição (primeira incorporação em qualquer inventário do MRE)
  ou, na falta dela, da data de incorporação. A primeira parcela mensal é acumulada no último dia do
  primeiro mês completo: incorporado em 07/12/2026 ou em 01/01/2027 → 1ª parcela em 31/01/2027;
  incorporado em 02/01/2027 → 1ª parcela em 28/02/2027.
- Depreciação acumulada = TRUNC((valor − valor × residual) ÷ vida útil × meses, casas decimais), bem a bem,
  com os meses limitados à vida útil. Residual e vida útil vêm da conta.
- Transferência entre inventários não muda valor nem depreciação: o destino mantém a data de aquisição.
- Baixa parcial é reavaliação: reduz o valor do bem e a depreciação acumulada a partir da sua data.
- Inventários de bens de terceiros não entram.

As funções de cálculo (`meses_depreciados`, `depreciacao`) não dependem do banco, para poderem ser
conferidas contra as planilhas.
"""
import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

CASAS = 2
ZERO = Decimal("0")


# ---------------------------------------------------------------- cálculo (sem banco)

def _indice_mes(d):
    return d.year * 12 + d.month


def inicio_depreciacao(aquisicao):
    """Primeiro dia do primeiro mês completo do bem (EOMONTH(d − 1) + 1 na planilha)."""
    antes = aquisicao - timedelta(days=1)
    return date(antes.year, antes.month, calendar.monthrange(antes.year, antes.month)[1]) + timedelta(days=1)


def meses_depreciados(aquisicao, em, vida_util):
    """Parcelas mensais acumuladas até a data `em` (o mês de `em` só conta se `em` for o último dia dele)."""
    m = _indice_mes(em + timedelta(days=1)) - _indice_mes(inicio_depreciacao(aquisicao))
    return max(0, min(m, vida_util))


def depreciacao(valor, residual, vida_util, aquisicao, em, casas=CASAS):
    """Depreciação acumulada do bem na data `em`, truncada nas casas decimais da moeda."""
    if valor is None or not vida_util:
        return ZERO
    valor = Decimal(valor)
    # multiplica antes de dividir: a conta exata evita truncar 62,6999… para 62,69 quando o valor é 62,70
    bruto = (valor - valor * Decimal(residual)) * meses_depreciados(aquisicao, em, vida_util) / vida_util
    return bruto.quantize(Decimal(1).scaleb(-casas), rounding=ROUND_DOWN)


# ---------------------------------------------------------------- dados

def _aquisicoes(vinculos, base_qs):
    """Data de aquisição de cada vínculo: a do bem (planilha, coluna I) ou a primeira incorporação do
    mesmo bem num inventário que não seja de terceiros."""
    from .models import Vinculo
    primeira = {}
    # subconsulta, não lista de ids: o SQLite limita o número de parâmetros (inventário da SERE: ~60 mil)
    for bem_id, d in (Vinculo.objects.filter(bem__in=base_qs.values("bem"), numero__inventario__terceiros=False)
                      .order_by("data_incorporacao").values_list("bem_id", "data_incorporacao")):
        primeira.setdefault(bem_id, d)
    return {v.pk: v.aquisicao_original or primeira.get(v.bem_id) or v.data_incorporacao
            for v in vinculos}


class _Linha:
    """Vínculo em forma leve (sem instanciar modelos): o inventário da SERE tem dezenas de milhares."""
    CAMPOS = ("pk", "bem_id", "conta_id", "aquisicao_original", "data_incorporacao", "data_baixa", "valor_inicial",
              "vinculo_origem_id", "forma_incorporacao", "motivo_baixa", "inventario_id", "moeda", "posto_id")
    __slots__ = CAMPOS

    def __init__(self, valores):
        for c, x in zip(self.CAMPOS, valores):
            setattr(self, c, x)


def _valores(v, baixas_parciais):
    """Segmentos de valor do vínculo: [(a partir de, valor)], em ordem. Antes da primeira baixa parcial,
    vale o valor anterior a ela; depois de cada uma, o valor resultante."""
    if not baixas_parciais:
        return [(None, v.valor_inicial)]
    seg = [(None, baixas_parciais[0].valor_antes)]
    for bp in baixas_parciais:
        seg.append((bp.data, bp.valor_depois))
    return seg


def _valor_em(segmentos, d):
    """Valor vigente na data d (a baixa parcial vale a partir do seu dia)."""
    valor = segmentos[0][1]
    for desde, v in segmentos[1:]:
        if d >= desde:
            valor = v
    return ZERO if valor is None else Decimal(valor)


# ---------------------------------------------------------------- relatório

@dataclass
class LinhaConta:
    conta: object
    saldo_inicial: Decimal = ZERO
    incorporacoes: Decimal = ZERO
    baixas: Decimal = ZERO
    reavaliacoes: Decimal = ZERO
    transf_entrada: Decimal = ZERO
    transf_saida: Decimal = ZERO
    saldo_final: Decimal = ZERO
    depr_inicial: Decimal = ZERO
    depr_incorporada: Decimal = ZERO
    depr_periodo: Decimal = ZERO
    depr_reavaliacoes: Decimal = ZERO
    depr_baixada: Decimal = ZERO
    depr_transf_entrada: Decimal = ZERO
    depr_transf_saida: Decimal = ZERO
    depr_final: Decimal = ZERO
    bens_ativos: int = 0

    @property
    def transferencias(self):
        return self.transf_entrada - self.transf_saida

    @property
    def depr_transferencias(self):
        return self.depr_transf_entrada - self.depr_transf_saida

    @property
    def confere(self):
        """As movimentações explicam a diferença entre os saldos (verificação interna do cálculo)."""
        v = (self.saldo_inicial + self.incorporacoes + self.transferencias - self.baixas - self.reavaliacoes
             == self.saldo_final)
        d = (self.depr_inicial + self.depr_incorporada + self.depr_transferencias + self.depr_periodo
             - self.depr_reavaliacoes - self.depr_baixada == self.depr_final)
        return v and d

    @property
    def vazia(self):
        return not any((self.saldo_inicial, self.saldo_final, self.incorporacoes, self.baixas, self.reavaliacoes,
                        self.transf_entrada, self.transf_saida, self.depr_inicial, self.depr_final))


CAMPOS_LINHA = ("saldo_inicial", "incorporacoes", "baixas", "reavaliacoes", "transf_entrada", "transf_saida",
                "saldo_final", "depr_inicial", "depr_incorporada", "depr_periodo", "depr_reavaliacoes",
                "depr_baixada", "depr_transf_entrada", "depr_transf_saida", "depr_final", "bens_ativos")


def somar(linhas, conta=None):
    """Soma várias LinhaConta (ex.: inventários de um posto) numa só."""
    total = LinhaConta(conta=conta)
    for l in linhas:
        for c in CAMPOS_LINHA:
            setattr(total, c, getattr(total, c) + getattr(l, c))
    return total


@dataclass
class Movimento:
    tipo: str          # incorporação, baixa, baixa parcial, transferência (entrada/saída)
    data: date
    vinculo: object
    valor: Decimal
    depreciacao: Decimal


@dataclass
class Relatorio:
    inicio: date        # saldo inicial: fim do dia anterior a `inicio`
    fim: date
    linhas: list = field(default_factory=list)
    movimentos: list = field(default_factory=list)
    moedas: set = field(default_factory=set)
    grupos: dict = field(default_factory=dict)
    detalhe: dict = field(default_factory=dict)

    def total(self, campo):
        return sum((getattr(l, campo) for l in self.linhas), ZERO)

    @property
    def confere(self):
        return all(l.confere for l in self.linhas)


def relatorio(vinculos_qs, inicio, fim, agrupar=None, detalhe=False):
    """Saldos e movimentações por conta entre `inicio` e `fim` (inclusive), para o conjunto de vínculos dado
    (ex.: todos os inventários de um posto siafizado). Transferências entre vínculos do próprio conjunto
    aparecem como transferências (somam zero se o valor não mudou); de/para fora, como entradas e saídas.
    Com `agrupar` (função vínculo → chave, ex.: o inventário), também monta as linhas de cada grupo em rel.grupos.
    Com `detalhe`, guarda a linha de cada bem em rel.detalhe {pk do vínculo: LinhaConta}."""
    from .models import BaixaParcial, Conta, Vinculo
    vespera = inicio - timedelta(days=1)
    base = (vinculos_qs.filter(numero__inventario__terceiros=False, data_incorporacao__lte=fim)
            .exclude(data_baixa__lt=inicio))
    vinculos = [_Linha(r) for r in base.values_list(
        "pk", "bem_id", "bem__conta_id", "bem__data_incorporacao_original", "data_incorporacao", "data_baixa",
        "valor_inicial", "vinculo_origem_id", "forma_incorporacao", "motivo_baixa", "numero__inventario_id",
        "numero__inventario__moeda", "numero__inventario__posto_id")]
    ids = {v.pk for v in vinculos}
    sucessores = defaultdict(list)
    for origem, destino in (Vinculo.objects.filter(vinculo_origem__in=base.values("pk"))
                            .values_list("vinculo_origem_id", "pk")):
        sucessores[origem].append(destino)
    bps = defaultdict(list)
    for bp in BaixaParcial.objects.filter(vinculo__in=base.values("pk")).order_by("data", "pk"):
        bps[bp.vinculo_id].append(bp)
    aquis = _aquisicoes(vinculos, base)
    contas = {c.pk: c for c in Conta.objects.all()}
    linhas = {pk: LinhaConta(conta=c) for pk, c in contas.items()}
    rel = Relatorio(inicio=inicio, fim=fim)

    for v in vinculos:
        conta = contas[v.conta_id]
        alvos = [linhas[conta.pk]]
        if agrupar:
            g = rel.grupos.setdefault(agrupar(v), {})
            alvos.append(g.setdefault(conta.pk, LinhaConta(conta=conta)))
        if detalhe:
            rel.detalhe[v.pk] = LinhaConta(conta=conta)
            alvos.append(rel.detalhe[v.pk])

        def soma(campo, valor_, alvos=alvos):
            for x in alvos:
                setattr(x, campo, getattr(x, campo) + valor_)
        rel.moedas.add(v.moeda)
        seg = _valores(v, bps[v.pk])
        dep = lambda valor, d: depreciacao(valor, conta.valor_residual, conta.vida_util_meses, aquis[v.pk], d)
        ativo_ini = v.data_incorporacao <= vespera and not (v.data_baixa and v.data_baixa <= vespera)
        ativo_fim = not (v.data_baixa and v.data_baixa <= fim)
        transf_in = bool(v.vinculo_origem_id and v.forma_incorporacao == "transferencia")
        interna_in = transf_in and v.vinculo_origem_id in ids
        interna_out = any(s in ids for s in sucessores.get(v.pk, ()))
        transf_out = bool(v.data_baixa and v.motivo_baixa == "transferencia")

        # ponto de partida
        a = vespera if ativo_ini else v.data_incorporacao
        valor = _valor_em(seg, a)
        acumulada = dep(valor, a)
        if ativo_ini:
            soma("saldo_inicial", valor)
            soma("depr_inicial", acumulada)
        else:
            mov = Movimento("transferência (entrada)" if transf_in else "incorporação", a, v, valor, acumulada)
            rel.movimentos.append(mov)
            if transf_in:
                soma("transf_entrada", valor)
                soma("depr_transf_entrada", acumulada)
            else:
                soma("incorporacoes", valor)
                soma("depr_incorporada", acumulada)
            if interna_in:
                mov.tipo = "transferência entre inventários (entrada)"

        # baixas parciais no período
        b = fim if ativo_fim else v.data_baixa
        for bp in bps[v.pk]:
            if a < bp.data <= b:
                soma("depr_periodo", dep(valor, bp.data) - acumulada)
                novo = ZERO if bp.valor_depois is None else bp.valor_depois
                reducao_dep = dep(valor, bp.data) - dep(novo, bp.data)
                soma("reavaliacoes", valor - novo)
                soma("depr_reavaliacoes", reducao_dep)
                rel.movimentos.append(Movimento("baixa parcial (reavaliação)", bp.data, v, valor - novo, reducao_dep))
                valor, acumulada = novo, dep(novo, bp.data)

        # até o fim do período (ou a baixa)
        final = dep(valor, b)
        soma("depr_periodo", final - acumulada)
        if ativo_fim:
            soma("saldo_final", valor)
            soma("depr_final", final)
            soma("bens_ativos", 1)
        else:
            mov = Movimento("transferência (saída)" if transf_out else "baixa", b, v, valor, final)
            if interna_out:
                mov.tipo = "transferência entre inventários (saída)"
            rel.movimentos.append(mov)
            if transf_out:
                soma("transf_saida", valor)
                soma("depr_transf_saida", final)
            else:
                soma("baixas", valor)
                soma("depr_baixada", final)

    # os objetos completos só são carregados para os bens que tiveram movimentação
    pks = {m.vinculo.pk for m in rel.movimentos}
    objetos = {}
    for i in range(0, len(pks), 500):
        lote = list(pks)[i:i + 500]
        objetos.update(Vinculo.objects.select_related("bem__conta", "numero__inventario__posto").in_bulk(lote))
    for m in rel.movimentos:
        m.vinculo = objetos[m.vinculo.pk]

    rel.linhas = [l for l in linhas.values() if not l.vazia]
    for chave, g in rel.grupos.items():
        rel.grupos[chave] = sorted((l for l in g.values() if not l.vazia), key=lambda l: l.conta.codigo)
    rel.linhas.sort(key=lambda l: l.conta.codigo)
    rel.movimentos.sort(key=lambda m: (m.data, m.vinculo.bem.conta.codigo, m.vinculo.numero.inventario.nome,
                                       m.vinculo.numero.numero))
    return rel


def mes(ano, m):
    return date(ano, m, 1), date(ano, m, calendar.monthrange(ano, m)[1])
