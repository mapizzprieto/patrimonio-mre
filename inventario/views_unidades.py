"""Telas de unidades (cadastro e de-para da carga) — inventários que usam unidades."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from . import unidades as un
from .permissoes import eh_cpat, exigir_cpat
from .models import Inventario, Unidade


def _inv(pk):
    inv = get_object_or_404(Inventario.objects.select_related("posto"), pk=pk)
    if not inv.usa_unidades:
        raise Http404("Este inventário não usa unidades.")
    return inv


@login_required
def unidades(request, pk):
    inv = _inv(pk)
    cpat = eh_cpat(request.user)
    if request.method == "POST":
        exigir_cpat(request.user)
        P, acao = request.POST, request.POST.get("acao")
        destino = reverse("unidades", args=[inv.pk])
        try:
            if acao in ("nova", "editar"):
                u = Unidade(inventario=inv) if acao == "nova" else get_object_or_404(Unidade, pk=P.get("id"), inventario=inv)
                u.sigla = " ".join(P.get("sigla", "").split())
                u.nome = " ".join(P.get("nome", "").split())
                u.secretaria = P.get("secretaria", "").strip()
                sup = P.get("superior")
                u.superior = get_object_or_404(Unidade, pk=sup, inventario=inv) if sup else None
                if u.superior and u.pk and u.superior.pk == u.pk:
                    raise ValidationError("Uma unidade não pode ser superior de si mesma.")
                u.ativa = P.get("ativa") == "1" if acao == "editar" else True
                if P.get("metodo") in Unidade.Metodo.values:
                    u.metodo = P["metodo"]
                u.full_clean()
                u.save()
                messages.success(request, f"Unidade {u.sigla} salva.")
                destino += f"#u{u.pk}"
            elif acao == "salvar_depara":
                por_sigla = {x.sigla.casefold(): x for x in inv.unidades.all()}
                for i in range(int(P.get("linhas", 0))):
                    texto = P.get(f"texto_{i}")
                    if texto is None:
                        continue
                    sigla = (P.get(f"unidade_{i}") or "").strip()
                    if sigla and sigla.casefold() not in por_sigla:
                        raise ValidationError(f"Sigla '{sigla}' não cadastrada (texto '{texto}').")
                    un.salvar_mapeamento(inv, texto, por_sigla.get(sigla.casefold()) if sigla else None)
                messages.success(request, "De-para salvo. Use “Aplicar aos bens” para preencher a carga.")
                destino += "?aba=depara" + ("&todos=1" if P.get("todos") else "")
            elif acao == "aplicar_depara":
                messages.success(request, f"{un.aplicar_mapeamentos(inv)} bens receberam unidade responsável.")
                destino += "?aba=depara"
            elif acao == "sugerir_salas":
                n = un.aplicar_sugestoes_salas(inv, resto_para_cpat=P.get("resto_cpat") == "1")
                messages.success(request, f"{n} salas receberam unidade responsável.")
        except ValidationError as e:
            messages.error(request, "; ".join(e.messages))
        return redirect(destino)

    aba = "depara" if request.GET.get("aba") == "depara" else "unidades"
    ctx = {"inv": inv, "aba": aba, "cpat": cpat, "pend": un.pendencias(inv)}
    if aba == "unidades":
        ctx["arvore"] = un.arvore(inv)
        ctx["todas"] = inv.unidades.order_by("sigla")
        ctx["metodos"] = Unidade.Metodo.choices
    else:
        textos = un.textos(inv)
        ctx["todos"] = request.GET.get("todos") == "1"
        pend = [t for t in textos if t["sem_unidade"] and not t["mapa"]]
        ctx.update(textos=textos if ctx["todos"] else pend, n_textos=len(textos), n_pend=len(pend),
                   pendentes_aplicar=sum(t["sem_unidade"] for t in textos if t["mapa"]),
                   siglas=inv.unidades.filter(ativa=True).order_by("sigla"))
    ctx["sugestoes_salas"] = len(un.sugestoes_salas(inv)) if cpat else 0
    return render(request, "inventario/unidades.html", ctx)
