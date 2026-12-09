"""Importação de planilhas pela CPAT, com simulação prévia, e gestão do inventário provisório resultante."""
import csv
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import forms as f
from . import services as s
from .importacao.planilha import ErroImportacao, importar, registrar
from .models import ImportacaoPlanilha, Inventario, Posto
from .permissoes import eh_cpat, exigir_cpat

PASTA_TEMP = Path(settings.BASE_DIR) / "tmp" / "importacao"
CHAVE_SESSAO = "importacao_pendente"


class _Desfazer(Exception):
    def __init__(self, resultado):
        self.resultado = resultado


def _limpar_temporarios(horas=24):
    if not PASTA_TEMP.exists():
        return
    limite = time.time() - horas * 3600
    for arq in PASTA_TEMP.glob("*.xlsx"):
        if arq.stat().st_mtime < limite:
            arq.unlink(missing_ok=True)


def _executar(dados, caminho, gravar, usuario):
    """Cria o posto novo (se for o caso) e importa como provisório. Sem `gravar`, desfaz tudo ao final."""
    def rodar():
        if dados["posto_id"]:
            posto = Posto.objects.get(pk=dados["posto_id"])
        else:
            posto = Posto(nome=dados["novo_posto"], cidade=dados["cidade"], pais=dados["pais"],
                          continente=dados["continente"],
                          siafizado={"sim": True, "nao": False}.get(dados["siafizado"]))
            posto.full_clean()
            posto.save()
        return importar(caminho, posto.nome, dados["inventario"], dados["moeda"] or None,
                        exige_chancelaria=posto.exige_chancelaria, provisorio=True)

    if gravar:
        with transaction.atomic():
            res = rodar()
            registrar(res, dados["arquivo"], usuario)
            return res
    try:
        with transaction.atomic():
            raise _Desfazer(rodar())
    except _Desfazer as d:
        return d.resultado


def agrupar(ocorrencias):
    """Ocorrências (dataclasses ou dicionários) agrupadas por categoria, da mais frequente à menos."""
    grupos = OrderedDict()
    for o in ocorrencias:
        o = o if isinstance(o, dict) else o.__dict__
        grupos.setdefault(o["categoria"], []).append(o)
    saida = []
    for cat, itens in sorted(grupos.items(), key=lambda kv: -len(kv[1])):
        imp = {i["importado"] for i in itens}
        saida.append({"categoria": cat, "qtd": len(itens), "itens": itens[:200], "excedente": max(0, len(itens) - 200),
                      "importado": "sim" if imp == {True} else "não" if imp == {False} else "em parte"})
    return saida


@login_required
def importar_planilha(request):
    exigir_cpat(request.user)
    pendente = request.session.get(CHAVE_SESSAO)

    if request.method == "POST" and request.POST.get("acao") in ("confirmar", "cancelar"):
        if not pendente or request.POST.get("token") != pendente["token"]:
            messages.error(request, "Simulação expirada. Envie a planilha novamente.")
            return redirect("importar_planilha")
        caminho = PASTA_TEMP / f"{pendente['token']}.xlsx"
        del request.session[CHAVE_SESSAO]
        if request.POST["acao"] == "cancelar" or not caminho.exists():
            caminho.unlink(missing_ok=True)
            messages.info(request, "Importação cancelada.")
            return redirect("importar_planilha")
        try:
            res = _executar(pendente["dados"], caminho, gravar=True, usuario=request.user)
        except (ErroImportacao, ValidationError) as e:
            messages.error(request, "; ".join(getattr(e, "messages", [str(e)])))
            return redirect("importar_planilha")
        finally:
            caminho.unlink(missing_ok=True)
        inv = Inventario.objects.get(posto__nome=res.posto, nome=Inventario.nome_padrao(res.inventario))
        messages.success(request, f"Planilha importada: {res.bens_importados} bens. O inventário está provisório até "
                                  f"a liberação.")
        return redirect("inventario", inv.pk)

    form = f.ImportarPlanilhaForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        _limpar_temporarios()
        PASTA_TEMP.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        caminho = PASTA_TEMP / f"{token}.xlsx"
        with open(caminho, "wb") as destino:
            for parte in c["arquivo"].chunks():
                destino.write(parte)
        dados = {"posto_id": c["posto"].pk if c["posto"] else None, "novo_posto": c["novo_posto"],
                 "cidade": c["cidade"], "pais": c["pais"], "continente": c["continente"],
                 "siafizado": c["siafizado"], "inventario": c["inventario"].strip(), "moeda": c["moeda"],
                 "arquivo": c["arquivo"].name}
        try:
            res = _executar(dados, caminho, gravar=False, usuario=request.user)
        except (ErroImportacao, ValidationError) as e:
            caminho.unlink(missing_ok=True)
            for m in getattr(e, "messages", [str(e)]):
                form.add_error(None, m)
        except Exception as e:  # planilha corrompida ou fora do modelo
            caminho.unlink(missing_ok=True)
            form.add_error(None, f"Não foi possível ler a planilha ({e.__class__.__name__}: {e}).")
        else:
            request.session[CHAVE_SESSAO] = {"token": token, "dados": dados}
            return render(request, "inventario/importar.html", {
                "simulacao": res, "grupos": agrupar(res.ocorrencias), "token": token, "dados": dados,
                "posto_nome": c["posto"].nome if c["posto"] else c["novo_posto"]})
    return render(request, "inventario/importar.html", {"form": form})


@login_required
def relatorio_importacao(request, pk):
    imp = get_object_or_404(ImportacaoPlanilha.objects.select_related("inventario__posto", "usuario"),
                            inventario_id=pk)
    if request.GET.get("formato") == "csv":
        resp = HttpResponse(content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="importacao-{imp.inventario_id}.csv"'
        resp.write("﻿")
        w = csv.writer(resp, delimiter=";")
        w.writerow(["categoria", "numero", "descricao", "detalhe", "linha importada"])
        for o in imp.ocorrencias:
            w.writerow([o["categoria"], o["numero"] or "", o["descricao"], o["detalhe"],
                        "sim" if o["importado"] else "não"])
        return resp
    return render(request, "inventario/importacao.html", {
        "imp": imp, "inv": imp.inventario, "grupos": agrupar(imp.ocorrencias), "cpat": eh_cpat(request.user)})


@login_required
@require_POST
def liberar_inventario(request, pk):
    exigir_cpat(request.user)
    inv = get_object_or_404(Inventario, pk=pk)
    try:
        s.liberar_inventario(inv, usuario=request.user)
    except ValidationError as e:
        messages.error(request, "; ".join(e.messages))
    else:
        messages.success(request, "Inventário liberado: o posto já pode operar nele.")
    return redirect("inventario", inv.pk)


@login_required
def apagar_inventario(request, pk):
    exigir_cpat(request.user)
    inv = get_object_or_404(Inventario.objects.select_related("posto"), pk=pk)
    if not inv.provisorio:
        messages.error(request, "Só inventários provisórios podem ser apagados.")
        return redirect("inventario", inv.pk)
    if request.method == "POST":
        posto = inv.posto
        try:
            nome = s.apagar_inventario_provisorio(inv)
        except ValidationError as e:
            messages.error(request, "; ".join(e.messages))
            return redirect("inventario", inv.pk)
        messages.success(request, f"Inventário {nome} apagado. A planilha pode ser importada novamente.")
        return redirect("posto", posto.pk)
    return render(request, "inventario/apagar_inventario.html", {
        "inv": inv, "bens": inv.numeros.filter(bem__isnull=False).count(),
        "vagos": inv.numeros.filter(bem__isnull=True).count()})
