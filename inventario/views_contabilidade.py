"""Relatórios contábeis: conta × depreciação por posto siafizado e consolidado do EFNY (não siafizados)."""
from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from . import contabilidade as ct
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
    return render(request, "inventario/contabilidade.html", contexto)


def _resumo_postos(rel, postos, invs, fim):
    """Para cada posto do consolidado: inventários, contribuição por conta e datas de atualização."""
    from django.db.models import Max, Min
    from .models import BaixaParcial
    ids = [p.pk for p in postos]
    mov = {}
    for campo in ("data_incorporacao", "data_baixa"):
        for r in (Vinculo.objects.filter(numero__inventario__posto__in=ids, numero__inventario__terceiros=False,
                                         **{f"{campo}__lte": fim}).values("numero__inventario__posto")
                  .annotate(m=Max(campo))):
            k = r["numero__inventario__posto"]
            mov[k] = max(filter(None, (mov.get(k), r["m"])))
    for r in (BaixaParcial.objects.filter(vinculo__numero__inventario__posto__in=ids, data__lte=fim)
              .values("vinculo__numero__inventario__posto").annotate(m=Max("data"))):
        k = r["vinculo__numero__inventario__posto"]
        mov[k] = max(filter(None, (mov.get(k), r["m"])))
    # carga = registros criados pela importação (inclusão sem usuário); alteração = qualquer outro registro
    from django.db.models import Q
    h = Vinculo.history.filter(numero__inventario__posto__in=ids, numero__inventario__terceiros=False)
    carga = Q(history_type="+", history_user__isnull=True, history_change_reason__isnull=True)
    hist = {r["numero__inventario__posto"]: r for r in
            h.filter(carga).values("numero__inventario__posto").annotate(primeira=Min("history_date"))}
    for r in h.exclude(carga).values("numero__inventario__posto").annotate(ultima=Max("history_date")):
        hist.setdefault(r["numero__inventario__posto"], {})["ultima"] = r["ultima"]
    totais = {l.conta.pk: l for l in rel.linhas}
    resumo = []
    for p in postos:
        linhas = rel.grupos.get(p.pk, [])
        for l in linhas:
            t = totais.get(l.conta.pk)
            l.pct = (l.saldo_final / t.saldo_final * 100) if t and t.saldo_final else None
            l.pct_depr = (l.depr_final / t.depr_final * 100) if t and t.depr_final else None
            l.movimentacao = l.incorporacoes + l.transferencias - l.baixas - l.reavaliacoes
        hp = hist.get(p.pk, {})
        primeira, ultima = hp.get("primeira"), hp.get("ultima")
        resumo.append({
            "posto": p, "inventarios": [i for i in invs if i.posto_id == p.pk], "linhas": linhas,
            "ativos": sum(l.bens_ativos for l in linhas), "saldo": sum((l.saldo_final for l in linhas), ct.ZERO),
            "depr": sum((l.depr_final for l in linhas), ct.ZERO),
            "ultima_movimentacao": mov.get(p.pk), "importado": primeira,
            "ultima_alteracao": ultima,
        })
    return resumo


def _navegacao(ini, mes):
    if not mes:
        return None, None
    ant = ini - timedelta(days=1)
    prox = (ini.replace(day=28) + timedelta(days=4)).replace(day=1)
    return f"{ant:%Y-%m}", (f"{prox:%Y-%m}" if prox <= date.today() else None)


@login_required
def contabilidade_posto(request, pk):
    posto = get_object_or_404(Posto, pk=pk)
    ini, fim, mes = _periodo(request)
    invs = posto.inventarios.filter(terceiros=False)
    rel = ct.relatorio(Vinculo.objects.filter(numero__inventario__in=invs), ini, fim)
    ant, prox = _navegacao(ini, mes)
    return _render(request, rel, {
        "titulo": f"Contabilidade – {posto}", "posto": posto, "rel": rel, "ini": ini, "fim": fim, "mes": mes,
        "anterior": ant, "proximo": prox, "inventarios": invs,
        "terceiros": posto.inventarios.filter(terceiros=True),
        "aviso_siafi": None if posto.siafizado else (
            "Este posto não é siafizado: sua contabilidade é feita pelo EFNY, no consolidado dos postos não siafizados."
            if posto.siafizado is False else "A siafização deste posto não está informada."),
    })


@login_required
def contabilidade_efny(request):
    ini, fim, mes = _periodo(request)
    invs = Inventario.objects.filter(posto__siafizado=False, terceiros=False).select_related("posto")
    fora_moeda = [i for i in invs if i.moeda != "USD"]
    invs_ok = invs.filter(moeda="USD")
    rel = ct.relatorio(Vinculo.objects.filter(numero__inventario__in=invs_ok), ini, fim,
                       agrupar=lambda v: v.numero.inventario.posto_id)
    ant, prox = _navegacao(ini, mes)
    return _render(request, rel, {
        "resumo_postos": _resumo_postos(rel, Posto.objects.filter(siafizado=False).order_by("nome"), invs, fim),
        "titulo": "Contabilidade – EFNY (postos não siafizados)", "efny": True, "rel": rel, "ini": ini, "fim": fim,
        "mes": mes, "anterior": ant, "proximo": prox, "inventarios": invs_ok,
        "postos": Posto.objects.filter(siafizado=False).order_by("nome"),
        "nao_informados": Posto.objects.filter(siafizado__isnull=True).order_by("nome"),
        "fora_moeda": fora_moeda,
    })
