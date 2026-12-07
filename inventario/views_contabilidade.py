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
    rel = ct.relatorio(Vinculo.objects.filter(numero__inventario__in=invs_ok), ini, fim)
    ant, prox = _navegacao(ini, mes)
    return _render(request, rel, {
        "titulo": "Contabilidade – EFNY (postos não siafizados)", "efny": True, "rel": rel, "ini": ini, "fim": fim,
        "mes": mes, "anterior": ant, "proximo": prox, "inventarios": invs_ok,
        "postos": Posto.objects.filter(siafizado=False).order_by("nome"),
        "nao_informados": Posto.objects.filter(siafizado__isnull=True).order_by("nome"),
        "fora_moeda": fora_moeda,
    })
