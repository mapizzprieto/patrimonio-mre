"""Telas da verificação física. Regras em verificacao.py."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import locais as lc
from . import verificacao as vf
from .permissoes import eh_cpat, exigir_operacao, pode_operar
from .models import Inventario, Leitura, Local, SemEtiqueta, Verificacao, Vinculo


def _verif(request, pk, operar=True):
    v = get_object_or_404(Verificacao.objects.select_related("inventario__posto"), pk=pk)
    if operar:
        exigir_operacao(request.user, v.inventario.posto)
    return v


def _msg_erro(e):
    return "; ".join(getattr(e, "messages", [str(e)]))


# ---------------------------------------------------------------- lista de verificações / abertura

@login_required
def verificacoes(request, pk):
    inv = get_object_or_404(Inventario.objects.select_related("posto"), pk=pk)
    if request.method == "POST":
        exigir_operacao(request.user, inv.posto)
        try:
            tipo = Verificacao.Tipo.PARCIAL if request.POST.get("tipo") == "parcial" else Verificacao.Tipo.COMPLETO
            v = vf.abrir(inventario=inv, usuario=request.user, observacoes=request.POST.get("observacoes", ""), tipo=tipo)
        except ValidationError as e:
            messages.error(request, _msg_erro(e))
        else:
            messages.success(request, f"{v.get_tipo_display()} iniciado(a).")
            return redirect("coleta", v.pk) if v.parcial else redirect("verificacao", v.pk)
    return render(request, "inventario/verificacoes.html", {
        "inv": inv, "verificacoes": inv.verificacoes.select_related("aberta_por", "encerrada_por"),
        "aberta": inv.verificacoes.filter(situacao=Verificacao.Situacao.ANDAMENTO, tipo=Verificacao.Tipo.COMPLETO).first(),
        "parciais_abertas": inv.verificacoes.filter(situacao=Verificacao.Situacao.ANDAMENTO, tipo=Verificacao.Tipo.PARCIAL),
        "pode_operar": pode_operar(request.user, inv.posto)})


# ---------------------------------------------------------------- painel e listas

@login_required
def verificacao(request, pk):
    verif = _verif(request, pk, operar=False)
    ls = vf.listas(verif)
    cont = vf.contagens(ls, parcial=verif.parcial)
    padrao = 1 if verif.parcial else 3
    n = int(request.GET["lista"]) if request.GET.get("lista", "").isdigit() else padrao
    n = n if n in cont else padrao
    from django.core.paginator import Paginator
    pagina = Paginator(ls[n], 100).get_page(request.GET.get("p"))
    itens = list(pagina)
    if n == 4 and not verif.parcial and any(not s.vinculo_identificado_id for s in itens):
        cand = vf.candidatos(ls[3])
        for s in itens:
            s.sugeridos = vf.sugestoes(s, cand) if not s.vinculo_identificado_id else []
    return render(request, "inventario/verificacao.html", {
        "verif": verif, "inv": verif.inventario, "contagens": cont, "n": n, "titulo": cont[n]["titulo"],
        "itens": itens, "pagina": pagina, "pode_operar": pode_operar(request.user, verif.inventario.posto) and verif.aberta,
        "pode_aplicar": pode_operar(request.user, verif.inventario.posto) and not verif.aberta
                        and not verif.resultados_aplicados_em and not verif.parcial,
        "inventarios_posto": verif.inventario.posto.inventarios.exclude(pk=verif.inventario_id),
        "cpat": eh_cpat(request.user),
    })


@login_required
@require_POST
def acao_lista(request, pk):
    """Ações de resolução a partir das listas. Volta à mesma lista."""
    verif = _verif(request, pk)
    acao, lista = request.POST.get("acao"), request.POST.get("lista", "3")
    try:
        if acao in ("resolver", "reabrir", "confere", "nao_confere_resolvido", "separar"):
            item = get_object_or_404(Leitura, pk=request.POST["leitura"], verificacao=verif) if request.POST.get("leitura") \
                else get_object_or_404(SemEtiqueta, pk=request.POST["sem"], verificacao=verif)
            if acao == "resolver":
                vf.resolver(item, request.POST.get("nota", ""))
            elif acao == "reabrir":
                vf.reabrir_item(item)
            elif acao == "confere":
                vf.resolver_nao_confere(item, e_o_bem=True, nota=request.POST.get("nota", ""))
            elif acao == "nao_confere_resolvido":
                vf.resolver_nao_confere(item, e_o_bem=False, nota=request.POST.get("nota", ""))
            elif acao == "separar":
                vf.separar_duplicata(item, descricao=request.POST.get("descricao", ""), usuario=request.user)
        elif acao == "identificar":
            se = get_object_or_404(SemEtiqueta, pk=request.POST["sem"], verificacao=verif)
            if request.POST.get("vinculo"):
                alvo = get_object_or_404(Vinculo, pk=request.POST["vinculo"], numero__inventario=verif.inventario)
            else:
                num = request.POST.get("numero", "").strip()
                alvo = (Vinculo.objects.filter(numero__inventario=verif.inventario, numero__numero=int(num))
                        .order_by("-data_incorporacao").first() if num.isdigit() else None)
                if alvo is None:
                    raise ValidationError(f"Número {num or '(vazio)'} não encontrado neste inventário.")
            vf.identificar(se, alvo)
        elif acao == "desfazer_identificacao":
            vf.desfazer_identificacao(get_object_or_404(SemEtiqueta, pk=request.POST["sem"], verificacao=verif))
        else:
            raise ValidationError("Ação desconhecida.")
    except ValidationError as e:
        messages.error(request, _msg_erro(e))
    else:
        messages.success(request, "Registrado.")
    return redirect(reverse("verificacao", args=[verif.pk]) + f"?lista={lista}")


# ---------------------------------------------------------------- coleta

@login_required
def coleta(request, pk):
    verif = _verif(request, pk)
    if not verif.aberta:
        messages.error(request, "A verificação está encerrada.")
        return redirect("verificacao", verif.pk)
    inv = verif.inventario
    if request.method == "POST":  # novo local
        try:
            local = vf.obter_local(inventario=inv, predio=request.POST.get("predio"), andar=request.POST.get("andar"),
                                   sala=request.POST.get("sala"))
        except ValidationError as e:
            messages.error(request, _msg_erro(e))
            return redirect("coleta", verif.pk)
        return redirect(reverse("coleta", args=[verif.pk]) + f"?local={local.pk}")
    local = None
    if request.GET.get("local", "").isdigit():
        local = Local.objects.filter(pk=request.GET["local"], inventario=inv).first()
    pronto = local is not None or verif.parcial
    recentes = []
    if pronto:
        qs = verif.leituras.select_related("vinculo", "local", "usuario")
        qs = qs.filter(local=local) if local else qs.filter(usuario=request.user)
        recentes = [_json_leitura(l) for l in qs[:30]]
    return render(request, "inventario/coleta.html", {
        "verif": verif, "inv": inv, "local": local, "locais": inv.locais.exists(), "lista_locais": lc.ordenados(inv), "pronto": pronto,
        "predios": sorted({l.predio for l in inv.locais.all() if l.predio}),
        "recentes": recentes, "estados": Vinculo.Estado.choices,
        "inventarios_posto": [{"id": i.pk, "nome": str(i)} for i in inv.posto.inventarios.exclude(pk=inv.pk)],
        "sem_etiqueta_local": verif.sem_etiqueta.filter(local=local) if local else
                              (verif.sem_etiqueta.filter(usuario=request.user) if verif.parcial else []),
    })


def _json_leitura(l):
    v = l.vinculo
    if l.outro_inventario:
        classe, rotulo = "alerta", "Etiqueta de outro inventário" + (f" ({l.inventario_etiqueta})" if l.inventario_etiqueta_id else "")
    elif l.nao_confere:
        classe, rotulo = "alerta", "Não condiz com a descrição"
    elif l.duplicata_de_id:
        classe, rotulo = "alerta", "Mesma etiqueta de outro item"
    elif l.resultado == Leitura.Resultado.BAIXADO:
        classe, rotulo = "alerta", f"BAIXADO em {v.data_baixa:%d/%m/%Y}"
    else:
        classe, rotulo = "ok", "Ativo"
    alt = "; ".join(f"{ {'local_id': 'local', 'estado': 'estado', 'responsavel': 'responsável', 'unidade_id': 'carga', 'observacoes': 'observações', 'nao_localizado_desde': 'situação'}.get(c, c)}: {a['antes_txt']} → {a['depois_txt']}"
                    for c, a in (l.alteracoes or {}).items())
    return {"id": l.pk, "numero": l.numero, "local": str(l.local or "—"), "descricao": v.descricao if v else "",
            "alteracoes": alt, "local_registrado": (v.onde or "—") if v else "",
            "resultado": l.resultado, "classe": classe, "rotulo": rotulo,
            "estado": l.get_estado_observado_display() or "", "usuario": str(l.usuario or ""),
            "hora": timezone.localtime(l.atualizado_em).strftime("%d/%m %H:%M"),
            "pode_nao_confere": bool(v) and not l.nao_confere,
            "pode_obs": bool(v) and l.resultado == Leitura.Resultado.ATIVO and not l.nao_confere and not l.duplicata_de_id,
            "observacoes": (l.observacoes if l.observacoes is not None else v.observacoes) if v else "",
            "obs_registrada": l.observacoes is not None, "pode_outro": not l.outro_inventario}


@login_required
@require_POST
def api_leitura(request, pk):
    verif = _verif(request, pk)
    numero = "".join(ch for ch in request.POST.get("numero", "") if ch.isdigit())
    if not numero:
        return JsonResponse({"erro": "Número inválido."}, status=400)
    local = (get_object_or_404(Local, pk=request.POST["local"], inventario=verif.inventario)
             if request.POST.get("local") else None)
    try:
        situacao, leitura = vf.registrar_leitura(verificacao=verif, local=local, numero=int(numero),
                                                 usuario=request.user, estado=request.POST.get("estado", ""),
                                                 decisao=request.POST.get("decisao") or None,
                                                 responsavel=request.POST.get("responsavel", ""),
                                                 atualizar_local=request.POST.get("atualizar_local", "1") == "1")
    except ValidationError as e:
        return JsonResponse({"erro": _msg_erro(e)}, status=400)
    return JsonResponse({"situacao": situacao, "leitura": _json_leitura(leitura)})


@login_required
@require_POST
def api_acao(request, pk):
    leitura = get_object_or_404(Leitura.objects.select_related("verificacao__inventario__posto"), pk=pk)
    exigir_operacao(request.user, leitura.verificacao.inventario.posto)
    acao = request.POST.get("acao")
    try:
        if acao == "nao_confere":
            vf.marcar_nao_confere(leitura, request.POST.get("descricao", ""))
        elif acao == "outro_inventario":
            inv = None
            if request.POST.get("inventario", "").isdigit():
                inv = get_object_or_404(Inventario, pk=request.POST["inventario"])
            vf.marcar_outro_inventario(leitura, inv)
        elif acao == "observacoes":
            vf.registrar_observacoes(leitura, request.POST.get("texto", ""))
        elif acao == "desfazer":
            vf.desfazer_leitura(leitura)
            return JsonResponse({"removida": pk})
        else:
            return JsonResponse({"erro": "Ação desconhecida."}, status=400)
    except ValidationError as e:
        return JsonResponse({"erro": _msg_erro(e)}, status=400)
    leitura.refresh_from_db()
    return JsonResponse({"leitura": _json_leitura(leitura)})


@login_required
@require_POST
def api_sem_etiqueta(request, pk):
    verif = _verif(request, pk)
    local = (get_object_or_404(Local, pk=request.POST["local"], inventario=verif.inventario)
             if request.POST.get("local") else None)
    try:
        se = vf.registrar_sem_etiqueta(verificacao=verif, local=local, descricao=request.POST.get("descricao", ""),
                                       estado=request.POST.get("estado", ""), usuario=request.user)
    except ValidationError as e:
        return JsonResponse({"erro": _msg_erro(e)}, status=400)
    return JsonResponse({"id": se.pk, "descricao": se.descricao})


# ---------------------------------------------------------------- encerramento, relatório, aplicação

@login_required
def encerrar(request, pk):
    verif = _verif(request, pk)
    ls = vf.listas(verif)
    if request.method == "POST":
        try:
            vf.encerrar(verif, request.user)
        except ValidationError as e:
            messages.error(request, _msg_erro(e))
        else:
            messages.success(request, "Verificação parcial concluída." if verif.parcial
                             else "Inventário físico encerrado. O relatório está disponível.")
        return redirect("verificacao", verif.pk)
    return render(request, "inventario/encerrar.html", {"verif": verif, "inv": verif.inventario,
                                                        "contagens": vf.contagens(ls, parcial=verif.parcial)})


@login_required
@require_POST
def aplicar(request, pk):
    verif = _verif(request, pk)
    try:
        n = vf.aplicar_resultados(verif, request.user)
    except ValidationError as e:
        messages.error(request, _msg_erro(e))
    else:
        messages.success(request, f"Resultados aplicados: {n} bens com local ou estado atualizado.")
    return redirect("verificacao", verif.pk)


@login_required
def relatorio_pdf(request, pk):
    verif = _verif(request, pk, operar=False)
    if not verif.relatorio:
        messages.error(request, "O relatório é gerado no encerramento da verificação.")
        return redirect("verificacao", verif.pk)
    from .relatorio import gerar_pdf
    pdf = gerar_pdf(verif)
    resp = HttpResponse(pdf, content_type="application/pdf")
    nome = f"verificacao-{verif.inventario.posto}-{verif.inventario.nome}-{verif.encerrada_em:%Y%m%d}.pdf"
    resp["Content-Disposition"] = f'inline; filename="{nome.replace(" ", "_")}"'
    return resp
