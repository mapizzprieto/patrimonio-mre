"""Telas do inventário físico anual por unidade (SERE)."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import campanha as cp
from . import unidades as un
from .locais import chave_local
from .permissoes import eh_cpat, exigir_cpat, pode_inventariar, unidades_que_inventaria
from .models import Campanha, Local, Observacao, RelatorioUnidade, Unidade, Vinculo
from .views_unidades import _inv

O = Observacao.Tipo


def _erro(request, e):
    messages.error(request, "; ".join(getattr(e, "messages", [str(e)])))


def _rel(pk):
    return get_object_or_404(RelatorioUnidade.objects.select_related("campanha__inventario__posto", "unidade"), pk=pk)


def _exigir_inventariante(request, rel):
    if not pode_inventariar(request.user, rel.unidade):
        raise PermissionDenied("Você não é inventariante desta unidade.")


@login_required
def campanhas(request, pk):
    inv = _inv(pk)
    cpat = eh_cpat(request.user)
    if request.method == "POST":
        exigir_cpat(request.user)
        P = request.POST
        try:
            if P.get("acao") == "abrir":
                c = cp.abrir_campanha(inv, int(P.get("ano")), por=request.user)
                messages.success(request, f"{c} aberto.")
            elif P.get("acao") == "metodo":
                u = get_object_or_404(Unidade, pk=P.get("unidade"), inventario=inv)
                if P.get("metodo") in Unidade.Metodo.values:
                    u.metodo = P["metodo"]
                    u.save()
                    messages.success(request, f"Método de {u.sigla}: {u.get_metodo_display().lower()}.")
            elif P.get("acao") == "encerrar":
                c = get_object_or_404(Campanha, pk=P.get("campanha"), inventario=inv)
                from django.utils import timezone
                c.encerrada_em = timezone.now()
                c.save()
                messages.success(request, f"{c} encerrado.")
        except (ValidationError, ValueError) as e:
            _erro(request, e)
        return redirect("campanhas", inv.pk)
    camps, linhas = cp.painel(inv)
    atual = cp.campanha_atual(inv)
    minhas = list(unidades_que_inventaria(request.user).filter(inventario=inv)) if not cpat else []
    for u in minhas:
        u.rel = atual and RelatorioUnidade.objects.filter(campanha=atual, unidade=u).first()
    contagem = {}
    if atual:
        for s, _ in RelatorioUnidade.Situacao.choices:
            contagem[s] = atual.relatorios.filter(situacao=s).count()
        com_salas = {l["u"].pk for l in linhas if l["u"].n_salas}
        iniciadas = set(atual.relatorios.values_list("unidade_id", flat=True))
        contagem["nao_iniciado"] = len(com_salas - iniciadas)
    return render(request, "inventario/campanhas.html", {
        "inv": inv, "cpat": cpat, "camps": camps, "linhas": linhas, "atual": atual, "minhas": minhas,
        "pend": un.pendencias(inv), "metodos": Unidade.Metodo.choices, "ano_sugerido": date.today().year,
        "contagem": contagem,
    })


@login_required
@require_POST
def iniciar(request, campanha, unidade):
    c = get_object_or_404(Campanha, pk=campanha)
    u = get_object_or_404(Unidade, pk=unidade, inventario=c.inventario)
    if not pode_inventariar(request.user, u):
        raise PermissionDenied("Você não é inventariante desta unidade.")
    try:
        rel = cp.iniciar_relatorio(c, u, por=request.user)
    except ValidationError as e:
        _erro(request, e)
        return redirect("campanhas", c.inventario_id)
    return redirect("coleta_unidade", rel.pk)


@login_required
def coleta(request, pk):
    rel = _rel(pk)
    _exigir_inventariante(request, rel)
    if not rel.editavel:
        messages.info(request, "Este relatório já foi enviado à CPAT.")
        return redirect("relatorio_unidade", rel.pk)
    salas = sorted(cp.salas(rel), key=chave_local)
    sala = None
    sala_id = request.POST.get("sala") or request.GET.get("sala")
    if sala_id:
        sala = get_object_or_404(Local, pk=sala_id, unidade=rel.unidade)
    consulta = None
    if request.method == "POST" and sala:
        P, acao = request.POST, request.POST.get("acao")
        try:
            if acao == "consultar":
                n = int(P.get("numero", "").strip())
                consulta = cp.consultar(rel, n)
                consulta["numero"] = n
                consulta["ja_lida"] = cp._observacao_do_numero(rel, n)
            elif acao == "registrar":
                cp.registrar(rel, sala, int(P.get("numero")), por=request.user,
                             encontrado=P.get("encontrado", "1") == "1", confere=P.get("confere", "1") == "1",
                             estado=P.get("estado", ""), responsavel=P.get("responsavel", ""),
                             descricao=P.get("descricao", ""))
                return redirect(f"{reverse('coleta_unidade', args=[rel.pk])}?sala={sala.pk}#entrada")
            elif acao == "sem_etiqueta":
                cp.registrar_sem_etiqueta(rel, sala, por=request.user, descricao=P.get("descricao", ""),
                                          estado=P.get("estado", ""))
                messages.success(request, "Item sem etiqueta registrado.")
                return redirect(f"{reverse('coleta_unidade', args=[rel.pk])}?sala={sala.pk}")
            elif acao == "desfazer":
                cp.desfazer(get_object_or_404(Observacao, pk=P.get("obs"), relatorio=rel))
                return redirect(f"{reverse('coleta_unidade', args=[rel.pk])}?sala={sala.pk}")
            elif acao in ("conferir", "desconferir"):
                cp.conferir_sala(rel, sala, por=request.user, conferida=acao == "conferir")
                if acao == "conferir":
                    messages.success(request, f"Sala {sala} marcada como conferida.")
                return redirect(f"{reverse('coleta_unidade', args=[rel.pk])}?sala={sala.pk}")
        except ValueError:
            messages.error(request, "Digite só o número de patrimônio.")
        except ValidationError as e:
            _erro(request, e)
    conferidas = set(rel.salas_conferidas.values_list("local_id", flat=True))
    ctx = {"rel": rel, "inv": rel.campanha.inventario, "salas": salas, "sala": sala, "conferidas": conferidas,
           "consulta": consulta, "estados": Vinculo.Estado.choices}
    if sala:
        ctx["leituras"] = rel.observacoes.filter(local=sala, deduzida=False).select_related("vinculo__local").order_by("-momento")
        ctx["sala_conferida"] = sala.pk in conferidas
        if not rel.cega:
            lidos = {o.numero: o for o in rel.observacoes.exclude(tipo=O.SEM_ETIQUETA).filter(numero__isnull=False)}
            itens = list(cp.esperados(sala))
            for v in itens:
                v.obs = lidos.get(v.numero.numero)
            ctx["itens"] = itens
            ctx["pendentes"] = sum(1 for v in itens if v.obs is None)
    por_sala = {}
    for o in rel.observacoes.filter(deduzida=False).values_list("local_id", flat=True):
        por_sala[o] = por_sala.get(o, 0) + 1
    for l in salas:
        l.n_obs = por_sala.get(l.pk, 0)
    return render(request, "inventario/coleta_unidade.html", ctx)


@login_required
def enviar(request, pk):
    rel = _rel(pk)
    _exigir_inventariante(request, rel)
    if request.method == "POST":
        try:
            n = cp.enviar(rel, por=request.user, chefe=request.POST.get("chefe", ""),
                          supervisor=request.POST.get("supervisor", ""), declaracao=request.POST.get("declaracao") == "1")
            messages.success(request, f"Relatório enviado à CPAT ({n} bens não encontrados nas salas conferidas).")
            return redirect("relatorio_unidade", rel.pk)
        except ValidationError as e:
            _erro(request, e)
    conferidas = set(rel.salas_conferidas.values_list("local_id", flat=True))
    nao_conferidas = [l for l in cp.salas(rel) if l.pk not in conferidas]
    return render(request, "inventario/enviar_relatorio.html", {
        "rel": rel, "inv": rel.campanha.inventario, "resumo": cp.resumo(rel), "nao_conferidas": nao_conferidas})


@login_required
def relatorio(request, pk):
    rel = _rel(pk)
    cpat = eh_cpat(request.user)
    if request.method == "POST" and request.POST.get("acao") == "devolver":
        exigir_cpat(request.user)
        try:
            cp.devolver(rel, por=request.user, motivo=request.POST.get("motivo", ""))
            messages.success(request, "Relatório devolvido à unidade.")
        except ValidationError as e:
            _erro(request, e)
        return redirect("relatorio_unidade", rel.pk)
    filtro = request.GET.get("lista", "")
    obs = rel.observacoes.select_related("local", "vinculo__local", "vinculo__numero").order_by(
        "local__predio", "local__andar", "local__sala", "numero")
    listas = {
        "encontrados": obs.filter(tipo=O.ENCONTRADO, confere=True, vinculo__isnull=False),
        "nao_conferem": obs.filter(tipo=O.ENCONTRADO, confere=False),
        "sem_cadastro": obs.filter(tipo=O.ENCONTRADO, vinculo__isnull=True),
        "nao_encontrados": obs.filter(tipo=O.NAO_ENCONTRADO),
        "sem_etiqueta": obs.filter(tipo=O.SEM_ETIQUETA),
    }
    nomes = {"encontrados": "Encontrados", "nao_conferem": "Não conferem com o cadastro",
             "sem_cadastro": "Números sem cadastro ativo", "nao_encontrados": "Não encontrados",
             "sem_etiqueta": "Sem etiqueta"}
    filtro = filtro if filtro in listas else "nao_encontrados" if listas["nao_encontrados"].exists() else "encontrados"
    pagina = Paginator(listas[filtro], 100).get_page(request.GET.get("p"))
    conferidas = set(rel.salas_conferidas.values_list("local_id", flat=True))
    return render(request, "inventario/relatorio_unidade.html", {
        "rel": rel, "inv": rel.campanha.inventario, "cpat": cpat, "resumo": cp.resumo(rel),
        "abas": [(k, nomes[k], listas[k].count()) for k in listas], "filtro": filtro, "pagina": pagina,
        "pode_coletar": rel.editavel and pode_inventariar(request.user, rel.unidade),
        "nao_conferidas": [l for l in cp.salas(rel) if l.pk not in conferidas],
    })


@login_required
def processar(request, pk):
    rel = _rel(pk)
    exigir_cpat(request.user)
    carga = request.POST.get("carga", request.GET.get("carga", "1")) == "1"
    if request.method == "POST":
        try:
            res = cp.processar(rel, por=request.user, carga_acompanha=carga, aplicar_ids=request.POST.getlist("aplicar"))
            messages.success(request, "Relatório processado: " + ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in res.items()))
            return redirect("relatorio_unidade", rel.pk)
        except ValidationError as e:
            _erro(request, e)
    cat = cp.previa(rel, carga_acompanha=carga) if rel.situacao == RelatorioUnidade.Situacao.ENVIADO else {}
    ordem = [
        ("atualizar", "Serão atualizados", "Positivas mais recentes que a última observação aplicada; mudam local, carga, estado ou responsável, ou limpam “não localizado”."),
        ("nao_localizar", "Serão marcados como não localizados", "Deveriam estar na sala conferida e não estavam, sem observação posterior. Se o bem apareceu em outro relatório, isso é indicado."),
        ("dois_lugares", "Decisão da CPAT: encontrado também em outra sala", "O mesmo número aparece em outro relatório da campanha, em outra sala, com até 7 dias de diferença. Pode ser bem mudado de sala ou etiqueta duplicada. Marque para aplicar esta observação."),
        ("nao_confere", "Decisão da CPAT: não confere com o cadastro", "O inventariante indicou que o bem não corresponde à descrição. Marque para aplicar mesmo assim."),
        ("sem_cadastro", "Para análise: números sem cadastro ativo", "Inexistentes, vagos ou baixados. Nada é alterado."),
        ("sem_etiqueta", "Para análise: itens sem etiqueta", "Com possíveis bens não localizados de descrição parecida. Nada é alterado."),
        ("confirmados", "Confirmados sem mudança", "Só registram a data da observação."),
        ("antigas", "Ignoradas: há observação mais recente", "O bem já teve uma observação aplicada posterior a esta."),
        ("ignoradas", "Ignoradas", "Negativas que não se aplicam (o bem já está registrado em outra sala, foi baixado, ou há observação mais recente)."),
    ]
    secoes = [(k, t, d, cat.get(k, [])) for k, t, d in ordem]
    return render(request, "inventario/processar_relatorio.html", {
        "rel": rel, "inv": rel.campanha.inventario, "secoes": secoes, "carga": carga, "limite": 300})


@login_required
def compliance(request, pk):
    c = get_object_or_404(Campanha.objects.select_related("inventario__posto"), pk=pk)
    rels = {r.unidade_id: r for r in c.relatorios.select_related("enviado_por", "processado_por")}
    linhas, tot = [], {"unidades": 0, "enviados": 0, "processados": 0}
    for u in c.inventario.unidades.filter(ativa=True).order_by("sigla"):
        n_salas = u.locais.count()
        if not n_salas and u.pk not in rels:
            continue
        r = rels.get(u.pk)
        linhas.append({"u": u, "r": r, "n_salas": n_salas, "resumo": cp.resumo(r) if r else None})
        tot["unidades"] += 1
        if r and r.situacao in ("enviado", "processado"):
            tot["enviados"] += 1
        if r and r.situacao == "processado":
            tot["processados"] += 1
    return render(request, "inventario/compliance.html", {"c": c, "inv": c.inventario, "linhas": linhas, "tot": tot})


# ---------------------------------------------------------------- API da coleta (sem recarregar a página)

def _obs_json(o, sala):
    v = o.vinculo
    if o.tipo == O.SEM_ETIQUETA:
        rotulo, classe = "Sem etiqueta", "alerta"
    elif o.tipo == O.NAO_ENCONTRADO:
        rotulo, classe = "Não encontrado", "alerta"
    elif v is None or v.data_baixa:
        rotulo, classe = "Encontrado – sem cadastro ativo", "erro"
    elif o.confere is False:
        rotulo, classe = "Encontrado – não confere", "alerta"
    else:
        rotulo, classe = "Encontrado", "ok"
    detalhes = []
    if o.estado:
        detalhes.append(f"estado {o.get_estado_display().lower()}")
    if o.responsavel:
        detalhes.append(f"resp. {o.responsavel}")
    if o.tipo == O.ENCONTRADO and v and v.local_id != sala.pk:
        detalhes.append(f"registrado em {v.local or 'nenhum local'}")
    return {"id": o.pk, "numero": o.numero, "rotulo": rotulo, "classe": classe,
            "item": (v.descricao if v else o.descricao)[:90], "detalhes": ", ".join(detalhes),
            "obs": o.descricao if v else "", "tipo": o.tipo}


def _cadastro_json(info, numero):
    v = info["vinculo"]
    return {"numero": numero, "situacao": info["situacao"],
            "descricao": v.descricao if v else "", "estado": v.get_estado_display() if v else "",
            "responsavel": v.responsavel if v else "", "local": str(v.local) if v and v.local else "",
            "local_id": v.local_id if v else None}


@login_required
@require_POST
def api_coleta(request, pk):
    from django.http import JsonResponse
    rel = _rel(pk)
    _exigir_inventariante(request, rel)
    P = request.POST
    sala = get_object_or_404(Local, pk=P.get("sala"), unidade=rel.unidade)
    try:
        acao = P.get("acao")
        if acao == "consultar":
            n = int("".join(c for c in P.get("numero", "") if c.isdigit()) or "x")
            ja = cp._observacao_do_numero(rel, n)
            return JsonResponse({"cadastro": _cadastro_json(cp.consultar(rel, n), n),
                                 "ja_lida": str(ja.local) if ja else ""})
        if acao == "registrar":
            o = cp.registrar(rel, sala, int(P["numero"]), por=request.user, encontrado=P.get("encontrado", "1") == "1",
                             confere=P.get("confere", "1") == "1", estado=P.get("estado", ""),
                             responsavel=P.get("responsavel", ""), descricao=P.get("descricao", ""))
            return JsonResponse({"obs": _obs_json(o, sala)})
        if acao == "sem_etiqueta":
            o = cp.registrar_sem_etiqueta(rel, sala, por=request.user, descricao=P.get("descricao", ""),
                                          estado=P.get("estado", ""))
            return JsonResponse({"obs": _obs_json(o, sala)})
        if acao == "desfazer":
            o = get_object_or_404(Observacao, pk=P.get("obs"), relatorio=rel)
            numero = o.numero
            cp.desfazer(o)
            return JsonResponse({"desfeita": True, "numero": numero})
        return JsonResponse({"erro": "Ação desconhecida."}, status=400)
    except ValueError:
        return JsonResponse({"erro": "Digite só o número de patrimônio."})
    except ValidationError as e:
        return JsonResponse({"erro": "; ".join(e.messages)})
