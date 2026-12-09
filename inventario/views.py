"""Telas dos usuários (postos e CPAT). Toda operação passa por services.py."""
from datetime import date
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import forms as f
from . import services as s
from .permissoes import eh_cpat, exigir_operacao, pode_operar, postos_que_opera
from .models import Transito, Conta, Inventario, Numero, Posto, Vinculo

POR_PAGINA = 50


# ---------------------------------------------------------------- utilitários

def q_ativo(prefixo="", hoje=None):
    hoje = hoje or date.today()
    return Q(**{f"{prefixo}data_incorporacao__lte": hoje}) & (
        Q(**{f"{prefixo}data_baixa__isnull": True}) | Q(**{f"{prefixo}data_baixa__gt": hoje}))


def moeda(valor, cod):
    if valor is None:
        return "—"
    if round(valor, 2) == 0:
        valor = abs(valor)  # evita "-0,00"
    return f"{cod} " + f"{valor:,.2f}".replace(",", "#").replace(".", ",").replace("#", ".")


def _erros(form, exc):
    for m in getattr(exc, "messages", [str(exc)]):
        form.add_error(None, m)


def _inventario(request, pk, operar=True):
    inv = get_object_or_404(Inventario.objects.select_related("posto"), pk=pk)
    if operar:
        exigir_operacao(request.user, inv)
    return inv


def _vinculo(request, pk, operar=True):
    v = get_object_or_404(Vinculo.objects.select_related("numero__inventario__posto", "bem__conta"), pk=pk)
    if operar:
        exigir_operacao(request.user, v.numero.inventario)
    return v


def _operacao(request, *, titulo, form, botao, voltar, contexto=None, resumo=None, confirmar=False, hidden=None,
              resumo_titulo="Confira antes de confirmar"):
    voltar_url = (reverse("ficha", args=[voltar.pk]) if isinstance(voltar, Vinculo) else
                  reverse("posto", args=[voltar.pk]) if isinstance(voltar, Posto) else
                  reverse("inventario", args=[voltar.pk]))
    return render(request, "inventario/operacao.html", {
        "titulo": titulo, "form": form, "botao": botao, "voltar_url": voltar_url, "contexto": contexto,
        "resumo": resumo, "resumo_titulo": resumo_titulo, "confirmar": confirmar, "hidden": hidden or []})


def termos_busca(texto):
    """Divide a busca em termos. Trechos entre aspas valem como expressão exata
    ("Fayga Ostrower"); aspas soltas são ignoradas."""
    import re
    texto = texto.replace("\u201c", '"').replace("\u201d", '"')
    termos = [a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', texto)]
    return [t.strip().strip('"') for t in termos if t.strip().strip('"')]


def filtrar_vinculos(inv, params):
    """Filtros da lista do inventário. Usado também para 'baixar todos os resultados do filtro'."""
    qs = Vinculo.objects.filter(numero__inventario=inv).select_related("numero", "bem__conta", "local", "unidade")
    situacao = params.get("situacao", "ativo")
    hoje = date.today()
    if situacao == "ativo":
        qs = qs.filter(q_ativo(hoje=hoje))
    elif situacao == "baixado":
        qs = qs.filter(data_baixa__lte=hoje)
    elif situacao == "nao_incorporado":
        qs = qs.filter(data_incorporacao__gt=hoje)
    termo = (params.get("q") or "").strip()
    if termo:
        busca = Q()
        for palavra in termos_busca(termo):
            busca &= (Q(descricao__semacento=palavra) | Q(localizacao__semacento=palavra)
                      | Q(local__predio__semacento=palavra) | Q(local__sala__semacento=palavra)
                      | Q(observacoes__semacento=palavra) | Q(responsavel__semacento=palavra)
                      | Q(expediente_incorporacao__semacento=palavra) | Q(expediente_baixa__semacento=palavra))
        if termo.isdigit():
            busca |= Q(numero__numero=int(termo))
        qs = qs.filter(busca)
    if str(params.get("local", "")).isdigit():
        qs = qs.filter(local_id=params["local"])
    elif params.get("local") == "nenhum":
        qs = qs.filter(local__isnull=True)
    if str(params.get("unidade", "")).isdigit():
        qs = qs.filter(unidade_id=params["unidade"])
    elif params.get("unidade") == "nenhuma":
        qs = qs.filter(unidade__isnull=True)
    if params.get("nao_localizado") == "1":
        qs = qs.filter(nao_localizado_desde__isnull=False)
    if params.get("estado"):
        qs = qs.filter(estado="" if params["estado"] == "vazio" else params["estado"])
    if params.get("conta"):
        qs = qs.filter(bem__conta__codigo=params["conta"])
    if params.get("problema"):
        from .problemas import consultas
        alvo = consultas(inv).get(params["problema"])
        if alvo is not None:
            qs = qs.filter(pk__in=alvo.values("pk"))
    if params.get("ordem") == "crescente":
        return qs.order_by("numero__numero", "data_incorporacao")
    return qs.order_by("-numero__numero", "-data_incorporacao")


# ---------------------------------------------------------------- navegação



def _resumo_inventarios(postos_qs):
    hoje = date.today()
    return (Inventario.objects.filter(posto__in=postos_qs).select_related("posto")
            .annotate(ativos=Count("numeros__vinculos", filter=q_ativo("numeros__vinculos__", hoje)),
                      vagos=Count("numeros", filter=Q(numeros__bem__isnull=True), distinct=True),
                      ultimo=Max("numeros__numero"))
            .order_by("posto__nome", "nome"))


@login_required
def posto(request, pk):
    p = get_object_or_404(Posto, pk=pk)
    base = Vinculo.objects.filter(numero__inventario__posto=p).select_related("numero__inventario")
    return render(request, "inventario/posto.html", {
        "posto": p,
        "inventarios": _resumo_inventarios(Posto.objects.filter(pk=p.pk)),
        "incorporacoes": base.order_by("-data_incorporacao", "-pk")[:10],
        "baixas": base.filter(data_baixa__isnull=False).order_by("-data_baixa", "-pk")[:10],
        "sem_chancelaria": p.falta_chancelaria,
        "pode_operar": pode_operar(request.user, p),
        "a_receber": Transito.objects.filter(posto_destino=p, situacao=Transito.Situacao.EM_TRANSITO)
        .select_related("vinculo__numero__inventario__posto"),
        "enviados": Transito.objects.filter(vinculo__numero__inventario__posto=p,
                                            situacao=Transito.Situacao.EM_TRANSITO)
        .select_related("vinculo__numero__inventario", "posto_destino"),
    })


@login_required
def inicio(request):
    """Escolha de posto e inventário (todos os usuários) e busca de bens em todos os postos."""
    termo = (request.GET.get("q") or "").strip()
    resultados = None
    if termo:
        qs = Vinculo.objects.select_related("numero__inventario__posto", "bem__conta")
        busca = Q()
        for palavra in termos_busca(termo):
            busca &= Q(descricao__semacento=palavra) | Q(numero__inventario__posto__nome__semacento=palavra)
        resultados = qs.filter(busca).filter(q_ativo()).order_by("numero__inventario__posto__nome",
                                                                   "numero__inventario__nome", "numero__numero")[:200]
    meus = set(postos_que_opera(request.user).values_list("pk", flat=True)) if not eh_cpat(request.user) else set()
    # resumo por posto: nº de inventários e bens ativos somados
    por_posto = {}
    for i in _resumo_inventarios(Posto.objects.all()):
        r = por_posto.setdefault(i.posto_id, {"posto": i.posto, "inventarios": 0, "ativos": 0})
        r["inventarios"] += 1
        r["ativos"] += i.ativos
    for p in Posto.objects.exclude(pk__in=list(por_posto)):
        por_posto[p.pk] = {"posto": p, "inventarios": 0, "ativos": 0}
    linhas = sorted(por_posto.values(), key=lambda r: (r["posto"].pais or "~", r["posto"].nome))
    sere = [r for r in linhas if r["posto"].nome == "SERE"]
    ordem = [c for c, _ in Posto.Continente.choices]
    continentes = []
    for c, rotulo in list(Posto.Continente.choices) + [("", "Sem continente informado")]:
        doc = [r for r in linhas if r["posto"].nome != "SERE" and (r["posto"].continente or "") == c]
        if not doc:
            continue
        paises = []
        for r in doc:
            if not paises or paises[-1]["pais"] != (r["posto"].pais or ""):
                paises.append({"pais": r["posto"].pais or "", "postos": []})
            paises[-1]["postos"].append(r)
        continentes.append({"nome": rotulo, "postos": len(doc), "ativos": sum(r["ativos"] for r in doc), "paises": paises})
    return render(request, "inventario/inicio.html", {
        "sere": sere[0] if sere else None, "continentes": continentes,
        "meus_postos": [r for r in linhas if r["posto"].pk in meus],
        "postos_sem_chancelaria": [p for p in Posto.objects.all() if p.falta_chancelaria] if eh_cpat(request.user) else [],
        "provisorios": Inventario.objects.filter(provisorio=True).select_related("posto") if eh_cpat(request.user) else [],
        "termo": termo, "resultados": resultados})


@login_required
def inventario(request, pk):
    inv = _inventario(request, pk, operar=False)
    qs = filtrar_vinculos(inv, request.GET)
    pagina = Paginator(qs, POR_PAGINA).get_page(request.GET.get("p"))
    params = {k: v for k, v in request.GET.items() if k != "p"}
    params.setdefault("situacao", "ativo")
    return render(request, "inventario/inventario.html", {
        "inv": inv, "pagina": pagina, "total": pagina.paginator.count, "params": params,
        "querystring": urlencode(params), "estados": Vinculo.Estado.choices,
        "querystring_sem_ordem": urlencode({k: v for k, v in params.items() if k != "ordem"}),
        "contas": Conta.objects.filter(bens__vinculos__numero__inventario=inv).distinct(),
        "proximo": inv.proximo_numero(),
        "vagos": inv.numeros.filter(bem__isnull=True).order_by("numero"),
        "unidades": inv.unidades.order_by("sigla") if inv.usa_unidades else None,
        "pode_operar": pode_operar(request.user, inv),
    })


def _mudanca_legivel(c):
    """'local: «28» → «41»' vira 'Local: Anexo II · 3º andar · 322 → Anexo I · 6º andar · 627'."""
    campo = Vinculo._meta.get_field(c.field)
    nome = str(campo.verbose_name).capitalize()

    def valor(x):
        if x in (None, ""):
            return "—"
        if campo.is_relation:
            obj = campo.related_model.objects.filter(pk=x).first()
            return str(obj) if obj else f"(nº {x}, excluído)"
        if campo.choices:
            return dict(campo.flatchoices).get(x, x)
        if isinstance(x, bool):
            return "sim" if x else "não"
        if hasattr(x, "strftime"):
            return x.strftime("%d/%m/%Y")
        return str(x)
    return f"{nome}: {valor(c.old)} → {valor(c.new)}"


@login_required
def ficha(request, pk):
    v = _vinculo(request, pk, operar=False)
    trajetoria = v.bem.vinculos.select_related("numero__inventario__posto").order_by("data_incorporacao", "pk")
    alteracoes = []
    registros = list(v.history.select_related("history_user").order_by("-history_date")[:20])
    for novo, antigo in zip(registros, registros[1:] + [None]):
        if antigo is None:
            alteracoes.append((novo, ["registro criado"]))
        else:
            d = novo.diff_against(antigo)
            alteracoes.append((novo, [_mudanca_legivel(c) for c in d.changes
                                      if c.field not in ("ultima_observacao_em", "ultima_observacao_relatorio")]))
    return render(request, "inventario/ficha.html", {
        "v": v, "inv": v.numero.inventario, "trajetoria": trajetoria, "alteracoes": alteracoes,
        "situacao": v.situacao(), "valor": moeda(v.valor_inicial, v.numero.inventario.moeda),
        "pode_operar": pode_operar(request.user, v.numero.inventario),
        "pode_baixar": v.data_baixa is None,
        "pode_baixa_parcial": v.data_baixa is None and v.bem.conjunto is True,
        "rotulo_envio": rotulo_envio(v.numero.inventario),
        "transito": v.transitos.filter(situacao=Transito.Situacao.EM_TRANSITO).select_related("posto_destino").first(),
        "baixas_parciais": v.baixas_parciais.select_related("registrado_por"),
        "pode_reincorporar": (v.data_baixa is not None and not hasattr(v, "vinculo_seguinte")
                              and v.motivo_baixa != Vinculo.Motivo.TRANSFERENCIA
                              and not v.bem.vinculos.filter(data_baixa__isnull=True).exists()),
    })


# ---------------------------------------------------------------- operações no inventário

@login_required
def incorporar(request, pk):
    inv = _inventario(request, pk)
    form = f.IncorporarForm(request.POST or None, inventario=inv)
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        try:
            v = s.incorporar(inventario=inv, conta=c["conta"], data=c["data"], expediente=c["expediente"],
                             forma=c["forma"], descricao=c["descricao"], valor_inicial=c["valor_inicial"],
                             estado=c["estado"], local=c["local"], responsavel=c["responsavel"],
                             observacoes=c["observacoes"], data_incorporacao_original=c["data_incorporacao_original"],
                             numero_vago=c["numero_vago"], conjunto=c["conjunto"])
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"Bem incorporado sob o nº {v.numero.numero}.")
            return redirect("ficha", v.pk)
    return _operacao(request, titulo="Incorporar bem", form=form, botao="Incorporar", voltar=inv, contexto=inv,
                     resumo=[("Próximo número livre", inv.proximo_numero()), ("Moeda", inv.moeda)],
                     resumo_titulo="Inventário")


@login_required
def incorporar_lote(request, pk):
    inv = _inventario(request, pk)
    form = f.LoteForm(request.POST or None, inventario=inv)
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        qtd = c["quantidade"] or len(c["linhas"])
        primeiro = inv.proximo_numero()
        if not request.POST.get("confirmar"):
            exemplo = c["linhas"][:3] if c["linhas"] else [c["descricao"]]
            return _operacao(request, titulo="Incorporar lote", form=form, botao=f"Confirmar incorporação de {qtd} bens",
                             voltar=inv, contexto=inv, confirmar=True, resumo=[
                                 ("Quantidade", qtd), ("Números", f"{primeiro} a {primeiro + qtd - 1}"),
                                 ("Conta", c["conta"]), ("Valor unitário", moeda(c["valor_inicial"], inv.moeda)),
                                 ("Descrições (início)", " | ".join(exemplo))])
        comuns = {k: c[k] for k in ("valor_inicial", "estado", "local", "responsavel", "observacoes")}
        itens = ({"quantidade": c["quantidade"], "descricao": c["descricao"]} if c["quantidade"]
                 else {"itens": [{"descricao": l} for l in c["linhas"]]})
        try:
            lote = s.incorporar_lote(inventario=inv, conta=c["conta"], data=c["data"], expediente=c["expediente"],
                                     forma=c["forma"], conjunto=c["conjunto"], **itens, **comuns)
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"{len(lote)} bens incorporados: nº {lote[0].numero.numero} a "
                                      f"{lote[-1].numero.numero}.")
            return redirect(reverse("inventario", args=[inv.pk]) + "?" + urlencode({"q": c["expediente"]}))
    return _operacao(request, titulo="Incorporar lote", form=form, botao="Revisar", voltar=inv, contexto=inv,
                     resumo=[("Próximo número livre", inv.proximo_numero()), ("Moeda", inv.moeda)],
                     resumo_titulo="Inventário")


@login_required
def receber_transferencia(request, pk):
    inv = _inventario(request, pk)
    form = f.TransferenciaForm(request.POST or None, inventario=inv)
    if request.method == "POST" and form.is_valid():
        c, o = form.cleaned_data, form.origem
        oi = o.numero.inventario
        resumo = [("Origem", f"{oi} – nº {o.numero.numero}"), ("Descrição", o.descricao), ("Conta", o.bem.conta),
                  ("Valor inicial na origem", moeda(o.valor_inicial, oi.moeda)),
                  ("Incorporado na origem em", f"{o.data_incorporacao:%d/%m/%Y}"),
                  ("Primeira incorporação no MRE", f"{o.bem.primeira_incorporacao:%d/%m/%Y}"),
                  ("Número que receberá aqui", inv.proximo_numero())]
        if not request.POST.get("confirmar") or c["valor_inicial"] is None:
            if request.POST.get("confirmar"):
                form.add_error("valor_inicial", f"Informe o valor inicial em {inv.moeda}.")
            return _operacao(request, titulo="Receber transferência", form=form, botao="Confirmar transferência",
                             voltar=inv, contexto=inv, resumo=resumo, confirmar=True, resumo_titulo="Bem na origem")
        try:
            v = s.receber(vinculo_origem=o, inventario_destino=inv, data=c["data"], expediente=c["expediente"],
                          valor_inicial=c["valor_inicial"], usuario=request.user, descricao=c["descricao"] or None,
                          estado=c["estado"] or None, local=c["local"],
                          responsavel=c["responsavel"], observacoes=c["observacoes"])
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"Transferência registrada: nº {v.numero.numero} aqui; baixa em {oi} "
                                      f"nº {o.numero.numero}.")
            return redirect("ficha", v.pk)
    return _operacao(request, titulo="Receber transferência", form=form, botao="Buscar bem na origem", voltar=inv,
                     contexto=inv)


@login_required
def baixar_numeros(request, pk):
    inv = _inventario(request, pk)
    form = f.BaixaNumerosForm(request.POST or None, inventario=inv)
    if request.method == "POST" and form.is_valid():
        c, lote = form.cleaned_data, form.vinculos
        if not request.POST.get("confirmar"):
            return _operacao(request, titulo="Baixar por números", form=form, botao=f"Confirmar baixa de {len(lote)} bens",
                             voltar=inv, contexto=inv, confirmar=True, resumo=_resumo_baixa(lote))
        try:
            s.baixar_lote(vinculos=lote, data=c["data"], expediente=c["expediente"],
                          observacoes=c["observacoes"] or None)
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"{len(lote)} bens baixados.")
            return redirect("inventario", inv.pk)
    return _operacao(request, titulo="Baixar por números", form=form, botao="Revisar", voltar=inv, contexto=inv)


def _resumo_baixa(lote):
    amostra = [f"nº {v.numero.numero} – {v.descricao[:50]}" for v in lote[:5]]
    return [("Quantidade", len(lote)), ("Primeiros", " | ".join(amostra) + (" …" if len(lote) > 5 else ""))]


@login_required
@require_POST
def baixar_selecionados(request, pk):
    """Recebe a seleção da lista (ids marcados ou 'todos os resultados do filtro'), pede data e expediente."""
    inv = _inventario(request, pk)
    if request.POST.get("todos_do_filtro"):
        from django.http import QueryDict
        filtros = QueryDict(request.POST.get("filtros", ""))
        lote = list(filtrar_vinculos(inv, filtros).filter(data_baixa__isnull=True))
        hidden = [("todos_do_filtro", "1"), ("filtros", request.POST.get("filtros", ""))]
    else:
        ids = request.POST.getlist("sel")
        lote = list(Vinculo.objects.select_related("numero").filter(pk__in=ids, numero__inventario=inv)
                    .order_by("numero__numero"))
        hidden = [("sel", i) for i in ids]
    if not lote:
        messages.warning(request, "Nenhum bem ativo selecionado.")
        return redirect("inventario", inv.pk)
    form = f.BaixaForm(request.POST if request.POST.get("aplicar") else None)
    if form.is_bound and form.is_valid():
        c = form.cleaned_data
        try:
            s.baixar_lote(vinculos=lote, data=c["data"], expediente=c["expediente"],
                          observacoes=c["observacoes"] or None)
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"{len(lote)} bens baixados.")
            return redirect("inventario", inv.pk)
    return _operacao(request, titulo="Baixar bens selecionados", form=form, botao=f"Baixar {len(lote)} bens",
                     voltar=inv, contexto=inv, resumo=_resumo_baixa(lote), hidden=hidden + [("aplicar", "1")])


@login_required
def registrar_vago(request, pk):
    inv = _inventario(request, pk)
    form = f.VagoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            n = s.registrar_vago(inventario=inv, numero=form.cleaned_data["numero"],
                                 observacao=form.cleaned_data["observacao"])
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"Número {n.numero} registrado como vago.")
            return redirect("inventario", inv.pk)
    return _operacao(request, titulo="Registrar número vago", form=form, botao="Registrar", voltar=inv, contexto=inv,
                     resumo=[("Próximo número livre", inv.proximo_numero())], resumo_titulo="Inventário")


# ---------------------------------------------------------------- operações no bem

@login_required
def baixar(request, pk):
    v = _vinculo(request, pk)
    form = f.BaixaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        try:
            s.baixar(vinculo=v, data=c["data"], expediente=c["expediente"],
                     observacoes=(f"{v.observacoes}\n{c['observacoes']}".strip() if c["observacoes"] else None))
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, "Bem baixado.")
            return redirect("ficha", v.pk)
    return _operacao(request, titulo="Baixar bem", form=form, botao="Baixar", voltar=v, contexto=v.numero.inventario,
                     resumo=[("Bem", f"nº {v.numero.numero} – {v.descricao}")], resumo_titulo="Bem")


@login_required
def eliminar_registro(request, pk):
    """CPAT: elimina registro feito por equívoco (Manual de Patrimônio e Inventário, versão 2022, item 2.9)."""
    from datetime import date
    if not eh_cpat(request.user):
        raise PermissionDenied
    v = _vinculo(request, pk)
    inv = v.numero.inventario
    ultimo = not inv.numeros.filter(numero__gt=v.numero.numero).exists()
    form = f.EliminarRegistroForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            situacao = s.eliminar_registro(vinculo=v, motivo=form.cleaned_data["motivo"], data=date.today())
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"Registro eliminado. O número {v.numero.numero} ficou "
                                      f"{'livre para a próxima incorporação' if situacao == 'liberado' else 'como número vago'}.")
            return redirect("inventario", inv.pk)
    return _operacao(request, titulo="Eliminar registro", form=form, botao="Eliminar registro", voltar=v, contexto=inv,
                     resumo=[("Bem", f"nº {v.numero.numero} – {v.descricao}"),
                             ("Efeito", "o número é o último do inventário e ficará livre" if ultimo else
                              "o número ficará registrado como vago"),
                             ("Atenção", "o registro some do inventário; o histórico da eliminação fica no número")],
                     resumo_titulo="Registro feito por equívoco (Manual de Patrimônio e Inventário, versão 2022, item 2.9)")


@login_required
def baixa_parcial(request, pk):
    v = _vinculo(request, pk)
    if v.data_baixa:
        messages.error(request, "O bem já está baixado.")
        return redirect("ficha", v.pk)
    if not v.bem.conjunto:
        messages.error(request, "O bem não está marcado como conjunto de peças.")
        return redirect("ficha", v.pk)
    sug = s.sugestao_baixa_parcial(v.descricao)
    form = f.BaixaParcialForm(request.POST or None,
                              initial={"total_pecas": sug["total"], "descricao": v.descricao})
    resumo = [("Bem", f"nº {v.numero.numero} – {v.descricao}"), ("Valor atual", moeda(v.valor_inicial, v.numero.inventario.moeda))]
    if sug["cabecalho"] and sug["soma"] and sug["cabecalho"] != sug["soma"]:
        resumo.append(("Atenção", f"o cabeçalho diz {sug['cabecalho']} peças, mas a soma da lista dá {sug['soma']}"))
    confirmar = False
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        q, total = c["quantidade"], c["total_pecas"]
        nova = c["descricao"]
        # o "COM N PEÇAS" só é atualizado se quem registra ainda não o corrigiu
        if (not request.POST.get("confirmar") and nova.strip() != v.descricao.strip()
                and s._num_pecas_cabecalho(nova) == s._num_pecas_cabecalho(v.descricao)):
            nova = s.descricao_apos_baixa(nova, q)
        if not request.POST.get("confirmar"):
            if q >= total:
                form.add_error("quantidade", "Deve ser menor que o total de peças. Para baixar tudo, use a baixa do bem.")
            elif nova.strip() == v.descricao.strip():
                form.add_error("descricao", "Ajuste na descrição a quantidade das peças baixadas.")
            else:
                baixado = s.valor_pro_rata(v.valor_inicial, q, total)
                m = v.numero.inventario.moeda
                data = request.POST.copy()
                data["descricao"] = nova
                form = f.BaixaParcialForm(data)
                form.is_valid()
                resumo = [("Bem", f"nº {v.numero.numero}"),
                          ("Peças baixadas", f"{c['pecas']} ({q} de {total})"),
                          ("Valor antes", moeda(v.valor_inicial, m)),
                          ("Valor baixado (pro rata)", "—" if baixado is None else
                           f"{moeda(baixado, m)}  ({moeda(v.valor_inicial, m)} ÷ {total} × {q})"),
                          ("Valor depois", moeda(None if baixado is None else v.valor_inicial - baixado, m)),
                          ("Descrição antes", v.descricao), ("Descrição depois", nova)]
                confirmar = True
        else:
            try:
                s.baixa_parcial(vinculo=v, data=c["data"], expediente=c["expediente"], pecas=c["pecas"], quantidade=q,
                                total_pecas=total, descricao_nova=c["descricao"], observacoes=c["observacoes"],
                                usuario=request.user)
            except ValidationError as e:
                _erros(form, e)
            else:
                messages.success(request, f"Baixa parcial registrada: {q} de {total} peças.")
                return redirect("ficha", v.pk)
    return _operacao(request, titulo="Baixa parcial", form=form, botao="Confirmar baixa parcial" if confirmar else "Conferir",
                     voltar=v, contexto=v.numero.inventario, resumo=resumo, confirmar=confirmar,
                     resumo_titulo="Confira antes de confirmar" if confirmar else "Bem")


@login_required
def reincorporar(request, pk):
    v = _vinculo(request, pk)
    form = f.ReincorporarForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            novo = s.reincorporar(vinculo_baixado=v, **form.cleaned_data)
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"Bem reincorporado no nº {novo.numero.numero}.")
            return redirect("ficha", novo.pk)
    return _operacao(request, titulo="Reincorporar bem", form=form, botao="Reincorporar", voltar=v,
                     contexto=v.numero.inventario,
                     resumo=[("Bem", f"nº {v.numero.numero} – {v.descricao}"),
                             ("Baixado em", f"{v.data_baixa:%d/%m/%Y}" if v.data_baixa else "—")],
                     resumo_titulo="Vínculo baixado")


@login_required
def editar(request, pk):
    v = _vinculo(request, pk)
    if v.em_transito():
        messages.error(request, v.MSG_EM_TRANSITO)
        return redirect("ficha", v.pk)
    form = f.VinculoEditForm(request.POST or None, instance=v, pode_alterar_conta=eh_cpat(request.user))
    # correção feita pela CPAT a partir das listas de uma verificação: volta para a mesma lista
    from .models import Verificacao
    verif = None
    if request.GET.get("verificacao", "").isdigit() and eh_cpat(request.user):
        verif = Verificacao.objects.filter(pk=request.GET["verificacao"], inventario=v.numero.inventario).first()
    if request.method == "POST" and form.is_valid():
        if verif:
            form.instance._change_reason = f"Correção da CPAT na verificação de {verif.aberta_em:%d/%m/%Y}"
        form.save()
        messages.success(request, "Alterações salvas.")
        if verif:
            lista = request.GET.get("lista", "1")
            return redirect(reverse("verificacao", args=[verif.pk]) + f"?lista={lista if lista.isdigit() else 1}")
        return redirect("ficha", v.pk)
    resumo = [("Bem", f"nº {v.numero.numero}")]
    if verif:
        resumo.append(("Origem", f"{verif.get_tipo_display()} de {verif.aberta_em:%d/%m/%Y} (correção da CPAT)"))
    return _operacao(request, titulo="Editar bem", form=form, botao="Salvar", voltar=v, contexto=v.numero.inventario,
                     resumo=resumo, resumo_titulo="Bem")


# ---------------------------------------------------------------- locais e de-para

def _escolha(P, nome):
    """Seletor com opção "outro…": o valor vem do campo de texto ao lado."""
    v = P.get(nome, "")
    return P.get(nome + "_novo", "") if v == "__novo__" else v


@login_required
def locais(request, pk):
    from . import locais as lc
    from .models import Local
    inv = _inventario(request, pk, operar=False)
    operar = pode_operar(request.user, inv)
    if request.method == "POST":
        exigir_operacao(request.user, inv)
        acao, P = request.POST.get("acao"), request.POST
        try:
            if acao == "novo_local":
                lc.criar_local(inv, P.get("predio"), P.get("andar"), P.get("sala"))
                messages.success(request, "Local cadastrado.")
            elif acao == "editar_local":
                local = get_object_or_404(Local, pk=P.get("id"), inventario=inv)
                local.predio, local.andar, local.sala = (P.get("predio") or "").strip(), (P.get("andar") or "").strip(), (P.get("sala") or "").strip()
                if inv.usa_unidades and "unidade" in P:
                    local.unidade = inv.unidades.filter(pk=P["unidade"]).first() if P["unidade"] else None
                local.full_clean()
                local.save()
                messages.success(request, "Local atualizado.")
            elif acao == "unidade_grupo" and inv.usa_unidades:
                from . import unidades as un
                unidade = get_object_or_404(inv.unidades, pk=P.get("unidade"))
                andar = P.get("andar") if P.get("nivel") == "andar" else None
                n = un.atribuir_salas(inv, unidade, predio=P.get("predio", ""), andar=andar)
                messages.success(request, f"{n} salas atribuídas a {unidade.sigla}.")
            elif acao == "renomear":
                andar = P.get("andar") if P.get("nivel") == "andar" else None
                n = lc.renomear(inv, predio=P.get("predio", ""), andar=andar, novo=P.get("novo", ""))
                messages.success(request, f"{n} locais renomeados.")
            elif acao == "excluir_local":
                lc.excluir_local(get_object_or_404(Local, pk=P.get("id"), inventario=inv))
                messages.success(request, "Local excluído.")
            elif acao == "salvar_depara":
                por_nome = {str(l): l for l in inv.locais.all()}
                n = 0
                for i in range(int(P.get("linhas", 0))):
                    texto, escolha = P.get(f"texto_{i}"), P.get(f"escolha_{i}", "")
                    if texto is None:
                        continue
                    if escolha == "novo":
                        lc.salvar_mapeamento(inv, texto, local=lc.criar_local(
                            inv, _escolha(P, f"predio_{i}"), _escolha(P, f"andar_{i}"), P.get(f"sala_{i}")))
                    elif escolha == "ignorar":
                        lc.salvar_mapeamento(inv, texto, ignorar=True)
                    elif escolha == "existente":
                        nome = (P.get(f"existente_{i}") or "").strip()
                        alvo = por_nome.get(nome)
                        if alvo is None:
                            raise ValidationError(f"Local '{nome}' não encontrado (linha '{texto}').")
                        lc.salvar_mapeamento(inv, texto, local=alvo)
                    else:
                        lc.salvar_mapeamento(inv, texto)
                    n += 1
                messages.success(request, "De-para salvo. Use “Aplicar de-para aos bens” para preencher o local dos bens.")
            elif acao == "aplicar":
                messages.success(request, f"{lc.aplicar_mapeamentos(inv)} bens receberam local a partir do de-para.")
        except ValidationError as e:
            messages.error(request, "; ".join(getattr(e, "messages", [str(e)])))
        destino = reverse("locais", args=[inv.pk])
        if acao in ("salvar_depara", "aplicar"):
            destino += "?aba=depara" + ("&todos=1" if P.get("todos") else "")
        elif P.get("abrir"):
            destino += "#" + P["abrir"]
        return redirect(destino)
    aba = "depara" if request.GET.get("aba") == "depara" else "locais"
    textos = lc.textos_legados(inv)
    sem_depara = [t for t in textos if not t["mapa"]]
    todos = request.GET.get("todos") == "1"
    filtro_unidade = None
    qs_locais = None
    if inv.usa_unidades and request.GET.get("sem_unidade") == "1":
        qs_locais, filtro_unidade = inv.locais.filter(unidade__isnull=True), "sem unidade responsável"
    elif inv.usa_unidades and str(request.GET.get("unidade", "")).isdigit():
        u = get_object_or_404(inv.unidades, pk=request.GET["unidade"])
        qs_locais, filtro_unidade = inv.locais.filter(unidade=u), f"da unidade {u.sigla}"
    arv = lc.arvore(inv, qs_locais)
    return render(request, "inventario/locais.html", {
        "inv": inv, "aba": aba, "arvore": arv, "n_locais": sum(p["salas"] for p in arv),
        "so_sem_predio": len(arv) <= 1 and not (arv and arv[0]["predio"]),
        "predios": sorted({p["predio"] for p in arv if p["predio"]}),
        "andares": sorted({a["andar"] for p in arv for a in p["andares"] if a["andar"]}, key=lc.ordem_andar),
        "textos": textos if todos else sem_depara, "todos": todos, "n_textos": len(textos), "n_sem_depara": len(sem_depara),
        "locais": inv.locais.all(), "pode_operar": operar, "pendentes_aplicar": lc.pendentes_aplicar(inv),
        "estrutura": lc.estrutura(inv), "filtro_unidade": filtro_unidade, "unidades": inv.unidades.filter(ativa=True).order_by("sigla") if inv.usa_unidades else None,
    })


def falha_csrf(request, reason=""):
    """Página amigável para falha de verificação CSRF, com o motivo técnico para diagnóstico."""
    return render(request, "inventario/falha_csrf.html", {"motivo": reason}, status=403)


# ---------------------------------------------------------------- problemas do inventário

@login_required
def problemas(request, pk):
    from . import problemas as pb
    inv = _inventario(request, pk, operar=False)
    operar = pode_operar(request.user, inv)
    if request.method == "POST" and request.POST.get("acao") == "registrar_vagos":
        exigir_operacao(request.user, inv)
        try:
            ini, fim = int(request.POST["inicio"]), int(request.POST["fim"])
            obs = request.POST.get("observacao", "").strip() or "Registrado a partir da aba Problemas (buraco na numeração)."
            from django.db import transaction
            with transaction.atomic():
                existentes = set(inv.numeros.filter(numero__range=(ini, fim)).values_list("numero", flat=True))
                novos = [n for n in range(ini, fim + 1) if n not in existentes]
                if len(novos) > 1000:
                    raise ValidationError("Faixa grande demais (mais de 1.000 números) para registrar de uma vez.")
                for n in novos:
                    s.registrar_vago(inventario=inv, numero=n, observacao=obs)
        except (ValueError, KeyError):
            messages.error(request, "Faixa inválida.")
        except ValidationError as e:
            messages.error(request, "; ".join(getattr(e, "messages", [str(e)])))
        else:
            messages.success(request, f"{len(novos)} número(s) registrado(s) como vago(s).")
        return redirect("problemas", inv.pk)
    if request.method == "POST" and request.POST.get("acao") in ("conjunto_sim", "conjunto_nao"):
        exigir_operacao(request.user, inv)
        ids = [i for i in request.POST.getlist("vinculo") if i.isdigit()]
        bens = [v.bem for v in pb.candidatos_conjunto(inv).filter(pk__in=ids).select_related("bem")]
        sim = request.POST["acao"] == "conjunto_sim"
        n = s.classificar_conjuntos(bens, sim, usuario=request.user)
        if n:
            messages.success(request, f"{n} bem(ns) avaliado(s) como {'conjunto' if sim else 'não conjunto'}.")
        else:
            messages.error(request, "Nenhum bem selecionado.")
        return redirect(reverse("problemas", args=[inv.pk]) + "#conjuntos_a_avaliar")
    lista = pb.listar(inv)
    for p in lista:
        if p.link == "conjuntos":  # lista completa, para avaliar de uma vez
            p.exemplos = list(p.vinculos.select_related("numero").order_by("numero__numero"))
        elif p.vinculos is not None:
            p.exemplos = list(p.vinculos.select_related("numero").order_by("-numero__numero")[:8])
    return render(request, "inventario/problemas.html", {"inv": inv, "problemas": lista, "pode_operar": operar})


def rotulo_envio(inv):
    return "Enviar para posto" if inv.posto.nome == "SERE" else "Enviar para outro posto"


# ---------------------------------------------------------------- trânsito entre postos (Manual de Patrimônio e Inventário, versão 2022, item 10.7)

@login_required
def enviar_para_posto(request, pk):
    v = _vinculo(request, pk)
    form = f.EnviarPostoForm(request.POST or None, origem=v.numero.inventario.posto)
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        try:
            s.enviar_para_posto(vinculo=v, posto_destino=c["posto_destino"], data=c["data"],
                                expediente=c["expediente"], usuario=request.user)
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"Bem em trânsito para {c['posto_destino']}. Ele continua ativo aqui até "
                                      f"o posto de destino confirmar a chegada.")
            return redirect("ficha", v.pk)
    return _operacao(request, titulo=rotulo_envio(v.numero.inventario), form=form, botao="Registrar envio", voltar=v,
                     contexto=v.numero.inventario, resumo=[("Bem", f"nº {v.numero.numero} – {v.descricao}")],
                     resumo_titulo="Transferência entre postos (Manual de Patrimônio e Inventário, versão 2022, item 10.7)")


def _pode_mexer_no_transito(user, t):
    return pode_operar(user, t.vinculo.numero.inventario) or pode_operar(user, t.posto_destino)


@login_required
def cancelar_transito(request, pk):
    t = get_object_or_404(Transito.objects.select_related("vinculo__numero__inventario__posto", "posto_destino"), pk=pk)
    if not _pode_mexer_no_transito(request.user, t):
        raise PermissionDenied
    form = f.CancelarTransitoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            s.cancelar_transito(transito=t, usuario=request.user, motivo=form.cleaned_data["motivo"])
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, "Trânsito cancelado; a anotação foi retirada das observações do bem.")
            return redirect("ficha", t.vinculo_id)
    v = t.vinculo
    return _operacao(request, titulo="Cancelar trânsito", form=form, botao="Cancelar trânsito", voltar=v,
                     contexto=v.numero.inventario,
                     resumo=[("Bem", f"{v.numero.inventario} – nº {v.numero.numero} – {v.descricao}"),
                             ("Destino", t.posto_destino), ("Enviado em", f"{t.data_envio:%d/%m/%Y}"),
                             ("Expediente de referência", t.expediente)], resumo_titulo="Bem em trânsito")


@login_required
def receber_transito(request, pk):
    t = get_object_or_404(Transito.objects.select_related("vinculo__numero__inventario__posto", "posto_destino"),
                          pk=pk, situacao=Transito.Situacao.EM_TRANSITO)
    exigir_operacao(request.user, t.posto_destino)
    o = t.vinculo
    oi = o.numero.inventario
    form = f.ReceberTransitoForm(request.POST or None, transito=t)
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        try:
            v = s.receber(vinculo_origem=o, inventario_destino=c["inventario"], data=c["data"],
                          expediente=c["expediente"], valor_inicial=c["valor_inicial"], usuario=request.user,
                          observacoes=c["observacoes"])
        except ValidationError as e:
            _erros(form, e)
        else:
            messages.success(request, f"Bem recebido: nº {v.numero.numero} em {v.numero.inventario}; baixado em "
                                      f"{oi} nº {o.numero.numero}.")
            return redirect("ficha", v.pk)
    return _operacao(request, titulo="Receber bem em trânsito", form=form, botao="Confirmar chegada",
                     voltar=t.posto_destino, contexto=None,
                     resumo=[("Origem", f"{oi} – nº {o.numero.numero}"), ("Descrição", o.descricao),
                             ("Conta", o.bem.conta), ("Valor inicial na origem", moeda(o.valor_inicial, oi.moeda)),
                             ("Primeira incorporação no MRE", f"{o.bem.primeira_incorporacao:%d/%m/%Y}"),
                             ("Enviado em", f"{t.data_envio:%d/%m/%Y}, expediente {t.expediente}")],
                     resumo_titulo="Bem enviado")


MANUAL = settings.BASE_DIR / "documentos" / "manual-patrimonio-2022.pdf"


@login_required
def manual(request):
    """Manual de Patrimônio e Inventário, versão 2022. O arquivo fica fora do repositório (documentos/)."""
    from django.http import FileResponse, Http404
    if not MANUAL.exists():
        raise Http404("O manual ainda não foi colocado no servidor.")
    return FileResponse(open(MANUAL, "rb"), content_type="application/pdf",
                        filename="Manual de Patrimônio e Inventário (2022).pdf")
