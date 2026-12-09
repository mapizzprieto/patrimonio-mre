"""Unidades responsáveis (carga patrimonial) em inventários que usam unidades (SERE).

- Cada bem ativo tem uma unidade responsável (carga); cada sala tem a unidade responsável pela sala.
- A carga inicial vem do texto "unidade responsável" da planilha, por um de-para texto → unidade.
- A unidade das salas é sugerida pela unidade que tem mais bens na sala; a CPAT revisa.
- Bens de responsabilidade individual (ex.: tokens) não seguem a unidade da sala.
"""
import re
from collections import Counter, defaultdict

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Q
from simple_history.utils import bulk_update_with_history

from .models import Local, MapeamentoUnidade, Unidade, Vinculo

CPAT = "CPAT"


def cpat(inventario):
    return inventario.unidades.filter(sigla=CPAT).first()


def _chave(t):
    """Ignora maiúsculas, acentos e espaços repetidos."""
    from .locais import _sem_acento
    return _sem_acento(t)


# ---------------------------------------------------------------- de-para texto da planilha → unidade

def sugerir(texto, por_sigla, por_nome):
    """Sigla ou nome exatos; senão, a primeira sigla conhecida que aparece no texto
    ('CISET (CGAUD)' → CISET; 'DNU - DPAZ' → DNU). Textos sem sigla conhecida ficam sem sugestão."""
    k = _chave(texto)
    if k in por_sigla:
        return por_sigla[k]
    if k in por_nome:
        return por_nome[k]
    for token in re.split(r"[\s\-–/()|,;]+", texto or ""):
        u = por_sigla.get(_chave(token))
        if u:
            return u
    return None


def textos(inventario):
    """Textos distintos de unidade na planilha, com contagens, de-para salvo e sugestão."""
    unidades = list(inventario.unidades.all())
    por_sigla = {_chave(u.sigla): u for u in unidades}
    por_nome = {_chave(u.nome): u for u in unidades}
    mapas = {}
    for m in inventario.mapeamentos_unidade.select_related("unidade").order_by("pk"):
        mapas.setdefault(_chave(m.texto), m)
    linhas = (Vinculo.objects.filter(numero__inventario=inventario).exclude(unidade_responsavel="")
              .values("unidade_responsavel")
              .annotate(total=Count("pk"), ativos=Count("pk", filter=Q(data_baixa__isnull=True)),
                        sem_unidade=Count("pk", filter=Q(data_baixa__isnull=True, unidade__isnull=True)))
              .order_by("-ativos", "unidade_responsavel"))
    grupos = {}
    for l in linhas:  # grafias que só diferem em maiúsculas/acentos/espaços formam uma linha
        t, k = l["unidade_responsavel"], _chave(l["unidade_responsavel"])
        if k not in grupos:
            m = mapas.get(k)
            grupos[k] = {"texto": t, "variantes": [], "total": 0, "ativos": 0, "sem_unidade": 0,
                         "mapa": m.unidade if m else None, "sugestao": sugerir(t, por_sigla, por_nome)}
        else:
            grupos[k]["variantes"].append(t)
        for c in ("total", "ativos", "sem_unidade"):
            grupos[k][c] += l[c]
    return sorted(grupos.values(), key=lambda g: (-g["ativos"], g["texto"]))


@transaction.atomic
def salvar_mapeamento(inventario, texto, unidade):
    if unidade is None:
        MapeamentoUnidade.objects.filter(inventario=inventario, texto=texto).delete()
        return
    if unidade.inventario_id != inventario.pk:
        raise ValidationError("Unidade de outro inventário.")
    MapeamentoUnidade.objects.update_or_create(inventario=inventario, texto=texto, defaults={"unidade": unidade})


@transaction.atomic
def aplicar_mapeamentos(inventario):
    """Preenche a carga dos bens ativos sem unidade a partir do de-para. Devolve quantos mudaram."""
    mapas = {}
    for m in inventario.mapeamentos_unidade.filter(unidade__isnull=False).order_by("pk"):
        mapas.setdefault(_chave(m.texto), m.unidade_id)
    alvo = []
    for v in (Vinculo.objects.filter(numero__inventario=inventario, data_baixa__isnull=True, unidade__isnull=True)
              .exclude(unidade_responsavel="").exclude(transitos__situacao="em_transito")):
        u = mapas.get(_chave(v.unidade_responsavel))
        if u:
            v.unidade_id = u
            alvo.append(v)
    bulk_update_with_history(alvo, Vinculo, ["unidade"], batch_size=2000,
                             default_change_reason="Carga inicial: de-para da unidade da planilha")
    return len(alvo)


# ---------------------------------------------------------------- unidade das salas

def sugestoes_salas(inventario):
    """Para cada sala sem unidade: a unidade com mais bens ativos (de carga não individual) na sala."""
    cont = defaultdict(Counter)
    for local_id, unidade_id in (Vinculo.objects.filter(numero__inventario=inventario, data_baixa__isnull=True,
                                                        local__unidade__isnull=True, local__isnull=False,
                                                        unidade__isnull=False, responsabilidade_individual=False)
                                 .values_list("local_id", "unidade_id")):
        cont[local_id][unidade_id] += 1
    return {local_id: c.most_common(1)[0][0] for local_id, c in cont.items()}


@transaction.atomic
def aplicar_sugestoes_salas(inventario, *, resto_para_cpat=False):
    sug = sugestoes_salas(inventario)
    alvo = []
    padrao = cpat(inventario) if resto_para_cpat else None
    for l in inventario.locais.filter(unidade__isnull=True):
        u = sug.get(l.pk) or (padrao.pk if padrao else None)
        if u:
            l.unidade_id = u
            alvo.append(l)
    bulk_update_with_history(alvo, Local, ["unidade"], default_change_reason="Unidade da sala sugerida pela carga dos bens")
    return len(alvo)


@transaction.atomic
def atribuir_salas(inventario, unidade, *, predio, andar=None):
    """Atribui a unidade a todas as salas de um prédio (ou de um andar)."""
    qs = inventario.locais.filter(predio=predio)
    if andar is not None:
        qs = qs.filter(andar=andar)
    return qs.update(unidade=unidade)


# ---------------------------------------------------------------- carga ao mudar de local

def carga_sugerida(vinculo, novo_local):
    """Carga que acompanha a mudança de local: a unidade da sala, salvo responsabilidade individual."""
    if vinculo.responsabilidade_individual or novo_local is None or novo_local.unidade_id is None:
        return vinculo.unidade_id
    return novo_local.unidade_id


# ---------------------------------------------------------------- árvore para a tela de cadastro

def arvore(inventario):
    """Unidades em ordem de árvore (pela unidade superior), com nível, nº de salas e de bens de carga."""
    us = list(inventario.unidades.annotate(
        n_salas=Count("locais", distinct=True),
        n_bens=Count("carga", filter=Q(carga__data_baixa__isnull=True), distinct=True)).order_by("sigla"))
    filhos = defaultdict(list)
    ids = {u.pk for u in us}
    for u in us:
        filhos[u.superior_id if u.superior_id in ids else None].append(u)
    saida = []

    def visitar(pai, nivel):
        for u in filhos[pai]:
            u.nivel = nivel
            saida.append(u)
            visitar(u.pk, nivel + 1)
    visitar(None, 0)
    return saida


def pendencias(inventario):
    ativos = Vinculo.objects.filter(numero__inventario=inventario, data_baixa__isnull=True)
    return {
        "locais_sem_unidade": inventario.locais.filter(unidade__isnull=True).count(),
        "bens_sem_local": ativos.filter(local__isnull=True).count(),
        "bens_sem_unidade": ativos.filter(unidade__isnull=True).count(),
        "carga_fora_da_sala": ativos.filter(responsabilidade_individual=False, local__unidade__isnull=False,
                                            unidade__isnull=False).exclude(unidade=F("local__unidade")).count(),
        "nao_localizados": ativos.filter(nao_localizado_desde__isnull=False).count(),
    }
