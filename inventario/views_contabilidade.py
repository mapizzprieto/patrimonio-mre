"""Relatórios contábeis: conta × depreciação por posto siafizado e consolidado do EFNY (não siafizados)."""
from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from . import contabilidade as ct
from .permissoes import exigir_efny, ve_efny
from .models import Inventario, Posto, Vinculo


def _periodo(request):
    """?mes=AAAA-MM (padrão: último mês encerrado) ou ?inicio=AAAA-MM-DD&fim=AAAA-MM-DD."""
    g = request.GET
    try:
        if g.get("inicio") and g.get("fim"):
            ini, fim = date.fromisoformat(g["inicio"]), date.fromisoformat(g["fim"])
            if fim >= ini:
                return ini, fim, None
    except ValueError:
        pass
    try:
        ano, m = (int(x) for x in g.get("mes", "").split("-"))
        ini, fim = ct.mes(ano, m)
    except (ValueError, TypeError):
        anterior = date.today().replace(day=1) - timedelta(days=1)
        ini, fim = ct.mes(anterior.year, anterior.month)
    return ini, fim, f"{ini:%Y-%m}"


CAMPOS_TOTAIS = ("saldo_inicial", "incorporacoes", "transferencias", "baixas", "reavaliacoes", "saldo_final",
                 "depr_inicial", "depr_incorporada", "depr_transferencias", "depr_baixada", "depr_reavaliacoes",
                 "depr_periodo", "depr_final")


def _render(request, rel, contexto):
    contexto["totais"] = {c: rel.total(c) for c in CAMPOS_TOTAIS}
    q = request.GET.copy()
    q["formato"] = "xlsx"
    contexto["url_planilha"] = "?" + q.urlencode()
    q["bens"] = "1"
    contexto["url_planilha_bens"] = "?" + q.urlencode()
    contexto["movimentos_por_tipo"] = _por_tipo(rel.movimentos)
    return render(request, "inventario/contabilidade.html", contexto)


ORDEM_TIPOS = ["incorporação", "transferência (entrada)", "transferência entre inventários (entrada)",
               "baixa", "transferência (saída)", "transferência entre inventários (saída)",
               "baixa parcial (reavaliação)"]


def _por_tipo(movimentos):
    grupos = {}
    for m in movimentos:
        grupos.setdefault(m.tipo, []).append(m)
    chave = lambda t: ORDEM_TIPOS.index(t) if t in ORDEM_TIPOS else len(ORDEM_TIPOS)
    return [{"tipo": t, "itens": grupos[t], "valor": sum((m.valor for m in grupos[t]), ct.ZERO)}
            for t in sorted(grupos, key=chave)]


def _planilha(request, rel, titulo, subtitulo, vinculos_qs, por_posto, nome, postos=None):
    from django.http import HttpResponse
    from .contabilidade_xlsx import gerar
    com_bens = request.GET.get("bens") == "1"
    r = HttpResponse(gerar(rel, titulo, subtitulo, vinculos_qs, por_posto, postos, com_bens=com_bens),
                     content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{nome} {rel.inicio:%Y-%m-%d} a {rel.fim:%Y-%m-%d}.xlsx"'
    return r


def _arvore(rel, invs, por_posto):
    """Detalhamento de cada conta: postos (só no EFNY) → inventários. Os bens são carregados sob demanda.
    Preenche l.filhos em cada linha de rel.linhas e rel.por_posto {posto: [linhas por conta]}."""
    inv_por_id = {i.pk: i for i in invs}
    por_conta = {}  # conta → posto → [(inv, linha)]
    for inv_id, linhas in rel.grupos.items():
        inv = inv_por_id[inv_id]
        for l in linhas:
            por_conta.setdefault(l.conta.pk, {}).setdefault(inv.posto, []).append((inv, l))
    rel.por_posto = {}
    for L in rel.linhas:
        postos = por_conta.get(L.conta.pk, {})
        filhos = []
        for posto in sorted(postos, key=lambda p: p.nome):
            invs_l = sorted(postos[posto], key=lambda x: x[0].nome)
            soma = ct.somar([l for _, l in invs_l], conta=L.conta)
            rel.por_posto.setdefault(posto.pk, []).append(soma)
            c = f"c{L.conta.pk}"
            pai_inv = f"{c}-p{posto.pk}" if por_posto else c
            netos = [{"tipo": "inventario", "obj": i, "linha": l, "id": f"{c}-i{i.pk}", "pai": pai_inv,
                      "nivel": 2 if por_posto else 1} for i, l in invs_l]
            if por_posto:
                filhos.append({"tipo": "posto", "obj": posto, "linha": soma, "filhos": netos, "id": pai_inv,
                               "pai": c, "nivel": 1})
            else:
                filhos.extend(netos)
        L.filhos = filhos


def _ultimas_movimentacoes(inv_ids, fim):
    """Última movimentação lançada (incorporação, baixa ou baixa parcial) até `fim`, por inventário:
    {inventario_id: (data, tipo)}. É a data registrada no lançamento, como na planilha."""
    from django.db.models import Max
    from .models import BaixaParcial
    ult = {}

    def considera(inv, d, tipo):
        if d and (inv not in ult or d > ult[inv][0]):
            ult[inv] = (d, tipo)

    for campo, tipo in (("data_incorporacao", "incorporação"), ("data_baixa", "baixa")):
        for r in (Vinculo.objects.filter(numero__inventario__in=inv_ids, **{f"{campo}__lte": fim})
                  .values("numero__inventario").annotate(m=Max(campo))):
            considera(r["numero__inventario"], r["m"], tipo)
    for r in (BaixaParcial.objects.filter(vinculo__numero__inventario__in=inv_ids, data__lte=fim)
              .values("vinculo__numero__inventario").annotate(m=Max("data"))):
        considera(r["vinculo__numero__inventario"], r["m"], "baixa parcial")
    return ult


def _meses_entre(a, b):
    return (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0)


def _resumo_postos(rel, postos, invs, fim):
    """Para cada posto do consolidado: inventários, contribuição por conta e última movimentação."""
    invs = list(invs)
    ult = _ultimas_movimentacoes([i.pk for i in invs], fim)
    totais = {l.conta.pk: l for l in rel.linhas}
    resumo = []
    for p in postos:
        linhas = rel.por_posto.get(p.pk, [])
        for l in linhas:
            t = totais.get(l.conta.pk)
            l.pct = (l.saldo_final / t.saldo_final * 100) if t and t.saldo_final else None
            l.pct_depr = (l.depr_final / t.depr_final * 100) if t and t.depr_final else None
            l.movimentacao = l.incorporacoes + l.transferencias - l.baixas - l.reavaliacoes
        meus = [i for i in invs if i.posto_id == p.pk]
        for i in meus:
            i.ultima = ult.get(i.pk)
        datas = [(i.ultima, i) for i in meus if i.ultima]
        ultima = max(datas, key=lambda x: x[0][0]) if datas else None
        resumo.append({
            "posto": p, "inventarios": meus, "linhas": linhas,
            "ativos": sum(l.bens_ativos for l in linhas), "saldo": sum((l.saldo_final for l in linhas), ct.ZERO),
            "depr": sum((l.depr_final for l in linhas), ct.ZERO),
            "ultima": ultima and {"data": ultima[0][0], "tipo": ultima[0][1], "inventario": ultima[1],
                                  "meses": _meses_entre(ultima[0][0], fim)},
        })
    return resumo


def _por_continente(resumo):
    ordem = [c for c, _ in Posto.Continente.choices]
    grupos = {}
    for r in resumo:
        grupos.setdefault(r["posto"].continente or "", []).append(r)
    chaves = sorted(grupos, key=lambda c: ordem.index(c) if c in ordem else len(ordem))
    return [{"nome": c or "Sem continente informado", "postos": grupos[c],
             "saldo": sum((r["saldo"] for r in grupos[c]), ct.ZERO),
             "depr": sum((r["depr"] for r in grupos[c]), ct.ZERO),
             "ativos": sum(r["ativos"] for r in grupos[c])} for c in chaves]


def _navegacao(ini, mes):
    if not mes:
        return None, None
    ant = ini - timedelta(days=1)
    prox = (ini.replace(day=28) + timedelta(days=4)).replace(day=1)
    return f"{ant:%Y-%m}", (f"{prox:%Y-%m}" if prox <= date.today() else None)


@login_required
def contabilidade_posto(request, pk):
    posto = get_object_or_404(Posto, pk=pk)
    if posto.siafizado is False:
        exigir_efny(request.user)  # posto não siafizado: a contabilidade é do EFNY
    ini, fim, mes = _periodo(request)
    invs = posto.inventarios.filter(terceiros=False)
    qs = Vinculo.objects.filter(numero__inventario__in=invs)
    planilha = request.GET.get("formato") == "xlsx"
    rel = ct.relatorio(qs, ini, fim, agrupar=lambda v: v.inventario_id,
                       detalhe=planilha and request.GET.get("bens") == "1")
    if planilha:
        return _planilha(request, rel, f"Contabilidade – {posto}", ", ".join(i.nome for i in invs) + " · " +
                         ", ".join(sorted(rel.moedas)), qs, False, f"Contabilidade {posto}")
    ant, prox = _navegacao(ini, mes)
    _arvore(rel, list(invs), por_posto=False)
    return _render(request, rel, {
        "titulo": f"Contabilidade – {posto}", "posto": posto, "rel": rel, "ini": ini, "fim": fim, "mes": mes,
        "anterior": ant, "proximo": prox, "inventarios": invs,
        "terceiros": posto.inventarios.filter(terceiros=True), "ve_efny": ve_efny(request.user),
        "aviso_siafi": None if posto.siafizado else (
            "Este posto não é siafizado: sua contabilidade é feita pelo EFNY, no consolidado dos postos não siafizados."
            if posto.siafizado is False else "A siafização deste posto não está informada."),
    })


@login_required
def contabilidade_efny(request):
    exigir_efny(request.user)
    ini, fim, mes = _periodo(request)
    invs = Inventario.objects.filter(posto__siafizado=False, terceiros=False).select_related("posto")
    fora_moeda = [i for i in invs if i.moeda != "USD"]
    invs_ok = invs.filter(moeda="USD")
    qs = Vinculo.objects.filter(numero__inventario__in=invs_ok)
    planilha = request.GET.get("formato") == "xlsx"
    rel = ct.relatorio(qs, ini, fim, agrupar=lambda v: v.inventario_id,
                       detalhe=planilha and request.GET.get("bens") == "1")
    if planilha:
        _arvore(rel, list(invs_ok), por_posto=True)
        resumo = _resumo_postos(rel, Posto.objects.filter(siafizado=False).order_by("nome"), invs, fim)
        return _planilha(request, rel, "EFNY – Não Siafizados", "USD", qs, True,
                         "EFNY - Nao Siafizados", postos=resumo)
    ant, prox = _navegacao(ini, mes)
    _arvore(rel, list(invs_ok), por_posto=True)
    return _render(request, rel, {
        "resumo_postos": (resumo := _resumo_postos(rel, Posto.objects.filter(siafizado=False).order_by("nome"), invs, fim)),
        "resumo_continentes": _por_continente(resumo),
        "titulo": "EFNY – Não Siafizados", "efny": True, "rel": rel, "ini": ini, "fim": fim,
        "mes": mes, "anterior": ant, "proximo": prox, "inventarios": invs_ok,
        "postos": Posto.objects.filter(siafizado=False).order_by("nome"),
        "nao_informados": Posto.objects.filter(siafizado__isnull=True).order_by("nome"),
        "fora_moeda": fora_moeda,
    })


@login_required
def contabilidade_itens(request):
    """Bens de um inventário numa conta, no período (fragmento carregado ao abrir o inventário)."""
    from .models import Conta
    ini, fim, _ = _periodo(request)
    inv = get_object_or_404(Inventario, pk=request.GET.get("inventario"))
    if inv.posto.siafizado is False:
        exigir_efny(request.user)
    conta = get_object_or_404(Conta, pk=request.GET.get("conta"))
    qs = Vinculo.objects.filter(numero__inventario=inv, bem__conta=conta)
    rel = ct.relatorio(qs, ini, fim, agrupar=lambda v: v.pk)
    vinc = {v.pk: v for v in qs.filter(pk__in=rel.grupos.keys()).select_related("numero")}
    itens = []
    for pk, linhas in rel.grupos.items():
        if linhas:
            l = linhas[0]
            v = vinc[pk]
            eventos = [m.tipo for m in rel.movimentos if m.vinculo.pk == pk]
            itens.append({"v": v, "linha": l, "eventos": eventos})
    itens.sort(key=lambda x: x["v"].numero.numero)
    return render(request, "inventario/_contabilidade_itens.html", {
        "itens": itens, "nivel": int(request.GET.get("nivel", 3)), "pai": request.GET.get("pai", "")})
