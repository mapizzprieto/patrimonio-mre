"""Cadastro de locais e de-para das localizações herdadas das planilhas."""
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q

from .models import Leitura, Local, MapeamentoLocalizacao, Vinculo

_ANDAR = re.compile(r"^\s*(\d+)\s*[º°o]?\s*ANDAR\s*[,\-–:]?\s*(.*)$", re.IGNORECASE)


def _formatar(texto):
    """'SALA DOS VICE-CÔNSULES' -> 'Sala dos vice-cônsules' (só a primeira letra maiúscula)."""
    t = " ".join(texto.split()).strip(" ,-–")
    if any(ch.isdigit() for ch in t) or (" " not in t and ("-" in t or t != t.upper())):
        return t  # código (ex.: APOIO-ALM, S26, Santiago-Dantas): mantém como escrito
    return t[:1].upper() + t[1:].lower() if t else ""


_CODIGO = re.compile(r"^\s*([STst])\s*(\d{1,3})\s*$|^\s*([1-9])(\d{2})\s*$")


# Códigos de prédio usados na SERE
PREDIOS_SERE = {"AN1": "Anexo I", "AN2": "Anexo II", "PIT": "Palácio Itamaraty", "IRBR": "Instituto Rio Branco"}
_SERE = re.compile(r"^(?:(COMUNS|COPA|APOIO)-)?(AN1|AN2|PIT|IRBR)(?:-(.*))?$", re.IGNORECASE)


def _sugerir_sere(texto):
    """'AN1-614' -> Anexo I · 6º andar · 614; 'AN1-S-172' -> Anexo I · Subsolo · S-172;
    'PIT-2-15' -> Palácio Itamaraty · 2º andar · 2-15; 'IRBR-Sala-18' -> Instituto Rio Branco · Sala 18;
    'COPA-AN1-4' -> Anexo I · 4º andar · COPA-AN1-4. A sala mantém o código usado na SERE."""
    m = _SERE.match(texto.strip())
    if not m:
        return None
    area, cod, resto = m.group(1), m.group(2).upper(), (m.group(3) or "").strip()
    predio = PREDIOS_SERE[cod]
    if cod == "IRBR":
        return {"predio": predio, "andar": "", "sala": resto.replace("-", " ") if resto else "(prédio inteiro)"}
    partes = resto.split("-") if resto else []
    andar = ""
    if partes:
        p0 = partes[0].upper()
        if p0 == "S":
            andar = "Subsolo"
        elif p0 == "T":
            andar = "Térreo"
        elif p0.isdigit():
            andar = f"{int(p0)}º andar" if (len(p0) <= 2 and (len(partes) > 1 or area)) else f"{int(p0[:-2])}º andar"
    sala = texto.strip() if area else (resto or "(prédio inteiro)")
    return {"predio": predio, "andar": andar, "sala": sala}


def sugerir(texto):
    """Sugestão de prédio/andar/sala para um texto da planilha. É ponto de partida para revisão.

    Padrões reconhecidos:
      'Nº ANDAR, X'  -> andar 'Nº andar', sala 'X'          (ex.: CG Londres)
      'S01' / 'T04'  -> andar 'Subsolo' / 'Térreo', sala com o código como escrito
      '101' (3 dígitos) -> andar '1º andar', sala '101'      (ex.: E Londres, Residência)
    No resto, propõe o texto inteiro como sala."""
    sere = _sugerir_sere(texto or "")
    if sere:
        return sere
    c = _CODIGO.match(texto or "")
    if c:
        if c.group(1):
            return {"predio": "", "andar": "Subsolo" if c.group(1).upper() == "S" else "Térreo",
                    "sala": c.group(1).upper() + c.group(2)}
        return {"predio": "", "andar": f"{c.group(3)}º andar", "sala": c.group(3) + c.group(4)}
    m = _ANDAR.match(texto or "")
    if m:
        return {"predio": "", "andar": f"{m.group(1)}º andar", "sala": _formatar(m.group(2)) or "(andar inteiro)"}
    return {"predio": "", "andar": "", "sala": _formatar(texto)}


def textos_legados(inventario):
    """Textos de localização dos bens do inventário, com contagens e o de-para atual.
    Grafias que só diferem em maiúsculas, acentos ou espaços ('Santiago-Dantas', 'SANTIAGO-DANTAS',
    'santiago-dantas') formam uma linha só; o texto exibido é a grafia com mais bens."""
    linhas = (Vinculo.objects.filter(numero__inventario=inventario).exclude(localizacao="")
              .values("localizacao").annotate(total=Count("pk"),
                                              ativos=Count("pk", filter=Q(data_baixa__isnull=True)),
                                              sem_local=Count("pk", filter=Q(local__isnull=True)))
              .order_by("-total", "localizacao"))
    idx = mapas(inventario)
    grupos = {}
    for l in linhas:  # em ordem decrescente de bens: a primeira grafia de cada grupo é a principal
        g = grupos.get(_chave(l["localizacao"]))
        if g is None:
            grupos[_chave(l["localizacao"])] = {
                "texto": l["localizacao"], "variantes": [], "total": l["total"], "ativos": l["ativos"],
                "sem_local": l["sem_local"], "mapa": idx.get(_chave(l["localizacao"])),
                "sugestao": sugerir(l["localizacao"])}
        else:
            g["variantes"].append(l["localizacao"])
            for k in ("total", "ativos", "sem_local"):
                g[k] += l[k]
    return sorted(grupos.values(), key=lambda g: (-g["total"], g["texto"]))


def _sem_acento(t):
    import unicodedata
    t = unicodedata.normalize("NFKD", " ".join((t or "").split())).casefold()
    return "".join(c for c in t if not unicodedata.combining(c))


def _chave_campo(campo, valor):
    """Chave de comparação de prédio/andar/sala: ignora maiúsculas, acentos e espaços; para andar,
    '6', '6º', '6o andar' e '6º andar' são o mesmo; para sala, 'Sala 627' e '627' são a mesma."""
    k = _sem_acento(valor)
    if campo == "andar":
        o = ordem_andar(valor)
        return ("andar", o[0], o[1]) if o[0] in (1, 2, 3, 4) else k
    if campo == "sala":
        return re.sub(r"^sala\s+", "", k)
    return k


def grafia_existente(inventario, campo, valor, **filtro):
    """Devolve a grafia já cadastrada equivalente a 'valor' ('palacio  itamaraty' → 'Palácio Itamaraty';
    '6' → '6º andar'; 'Sala 627' → '627'); se não houver, o próprio valor arrumado."""
    valor = " ".join((valor or "").split())
    if not valor:
        return ""
    alvo = _chave_campo(campo, valor)
    for existente in inventario.locais.filter(**filtro).values_list(campo, flat=True).distinct():
        if existente and _chave_campo(campo, existente) == alvo:
            return existente
    return valor


def criar_local(inventario, predio, andar, sala):
    """Cria (ou reaproveita) a sala. Prédio e andar já cadastrados são reaproveitados com a grafia existente,
    para não surgir um segundo "Palácio Itamaraty" ou "Subsolo" por diferença de digitação."""
    predio = grafia_existente(inventario, "predio", predio)
    andar = grafia_existente(inventario, "andar", andar, predio=predio)
    sala = grafia_existente(inventario, "sala", sala, predio=predio, andar=andar)
    if not sala:
        raise ValidationError("A sala é obrigatória.")
    local, _ = Local.objects.get_or_create(inventario=inventario, predio=predio, andar=andar, sala=sala)
    return local


def estrutura(inventario):
    """{prédio: [andares em ordem]} dos locais cadastrados, para os seletores de prédio e andar."""
    est = {}
    for predio, andar in inventario.locais.values_list("predio", "andar").distinct():
        est.setdefault(predio, set()).add(andar)
    return {p: sorted(a, key=ordem_andar) for p, a in sorted(est.items())}


@transaction.atomic
def salvar_mapeamento(inventario, texto, *, local=None, ignorar=False):
    if local is not None and local.inventario_id != inventario.pk:
        raise ValidationError("Local de outro inventário.")
    if local is None and not ignorar:
        MapeamentoLocalizacao.objects.filter(inventario=inventario, texto=texto).delete()
        return None
    m, _ = MapeamentoLocalizacao.objects.update_or_create(
        inventario=inventario, texto=texto, defaults={"local": None if ignorar else local, "ignorar": ignorar})
    return m


def _chave(texto):
    """Comparação de textos de localização: ignora maiúsculas, acentos e espaços repetidos."""
    return _sem_acento(texto)


def mapas(inventario):
    """De-para indexado sem diferenciar maiúsculas ('An1-402' usa o mapeamento de 'AN1-402').
    Havendo grafias diferentes mapeadas para locais diferentes, vale a primeira cadastrada."""
    saida = {}
    for m in inventario.mapeamentos.select_related("local").order_by("pk"):
        saida.setdefault(_chave(m.texto), m)
    return saida


def _alvos(inventario):
    idx = {k: m for k, m in mapas(inventario).items() if m.local_id}
    for v in (Vinculo.objects.filter(numero__inventario=inventario, local__isnull=True).exclude(localizacao="")
              .exclude(transitos__situacao="em_transito")):
        m = idx.get(_chave(v.localizacao))
        if m:
            yield v, m


def pendentes_aplicar(inventario):
    return sum(1 for _ in _alvos(inventario))


def aplicar_mapeamentos(inventario):
    """Preenche o local dos bens a partir do de-para. Não mexe em bens que já têm local
    (definido por edição ou verificação física). Devolve quantos bens foram atualizados."""
    from collections import defaultdict

    from simple_history.utils import bulk_update_with_history

    por_mapa = defaultdict(list)
    for v, m in _alvos(inventario):
        v.local_id = m.local_id
        por_mapa[m.texto].append(v)
    for texto, alvo in por_mapa.items():
        bulk_update_with_history(alvo, Vinculo, ["local"], default_change_reason=f"De-para de localização: '{texto}'")
    return sum(len(a) for a in por_mapa.values())


def excluir_local(local):
    if local.vinculos.exists() or Leitura.objects.filter(local=local).exists() or local.mapeamentos.exists():
        raise ValidationError("Este local está em uso (bens, leituras ou de-para) e não pode ser excluído.")
    local.delete()


# ---------------------------------------------------------------- hierarquia (só de apresentação)
# O local continua sendo prédio + andar + sala em texto; a tela agrupa por prédio e andar.

_NUM = re.compile(r"(\d+)")


def ordem_andar(andar):
    """Chave de ordenação: (sem andar), subsolos (do mais fundo ao mais raso), Térreo, Mezanino,
    1º, 2º, … e, por fim, qualquer outro texto em ordem alfabética."""
    a = (andar or "").strip().casefold()
    m = _NUM.search(a)
    n = int(m.group(1)) if m else 0
    if not a:
        return (0, 0, "")
    if "subsolo" in a:
        return (1, -(n or 1), a)
    if "térreo" in a or "terreo" in a:
        return (2, 0, a)
    if "mezanino" in a or "sobreloja" in a:
        return (3, 0, a)
    if m and ("andar" in a or a.rstrip("ºª°o ").isdigit()):
        return (4, n, a)
    return (5, 0, a)


def _ordem_sala(sala):
    m = _NUM.search(sala or "")
    return ((sala or "").casefold() if not m else (sala or "")[:m.start()].casefold(), int(m.group(1)) if m else -1,
            (sala or "").casefold())


def chave_local(l):
    return ((l.predio or "").casefold(), ordem_andar(l.andar), _ordem_sala(l.sala))


def arvore(inventario, locais_qs=None):
    """[{predio, bens, andares: [{andar, bens, salas: [Local com .bens]}]}], na ordem de exibição."""
    base = locais_qs if locais_qs is not None else inventario.locais.all()
    locais = sorted(base.select_related("unidade").annotate(bens=Count("vinculos", filter=Q(vinculos__data_baixa__isnull=True))),
                    key=chave_local)
    saida = []
    for l in locais:
        if not saida or saida[-1]["predio"] != l.predio:
            saida.append({"predio": l.predio, "bens": 0, "salas": 0, "andares": []})
        p = saida[-1]
        if not p["andares"] or p["andares"][-1]["andar"] != l.andar:
            p["andares"].append({"andar": l.andar, "bens": 0, "salas": []})
        a = p["andares"][-1]
        a["salas"].append(l)
        a["bens"] += l.bens
        p["bens"] += l.bens
        p["salas"] += 1
    return saida


def escolhas(inventario, vazio="—"):
    """Opções agrupadas por prédio · andar, para selects (<optgroup>)."""
    grupos, saida = {}, [("", vazio)]
    for l in sorted(inventario.locais.all(), key=chave_local):
        rotulo = " · ".join(x for x in (l.predio, l.andar) if x) or "Salas"
        if rotulo not in grupos:
            grupos[rotulo] = []
            saida.append((rotulo, grupos[rotulo]))
        grupos[rotulo].append((l.pk, l.sala))
    return saida


@transaction.atomic
def renomear(inventario, *, predio, andar=None, novo):
    """Renomeia um prédio (andar=None) ou um andar de um prédio, em todas as salas abaixo.
    Recusa se o novo nome juntar duas salas iguais (ex.: renomear '6o andar' para '6º andar' quando
    os dois têm a sala 614): nesse caso os locais devem ser unificados à mão."""
    from simple_history.utils import bulk_update_with_history

    novo = " ".join((novo or "").split())
    qs = inventario.locais.filter(predio=predio)
    if andar is not None:
        qs = qs.filter(andar=andar)
    alvo = list(qs)
    campo = "predio" if andar is None else "andar"
    if not alvo or getattr(alvo[0], campo) == novo:
        return 0
    chaves = lambda l: (novo if campo == "predio" else l.predio, novo if campo == "andar" else l.andar, l.sala)
    existentes = set(inventario.locais.exclude(pk__in=[l.pk for l in alvo]).values_list("predio", "andar", "sala"))
    conflito = sorted(" · ".join(x for x in c if x) for c in map(chaves, alvo) if c in existentes)
    if conflito:
        raise ValidationError(f"Já existem os locais {', '.join(conflito[:10])}{' …' if len(conflito) > 10 else ''}. "
                              "Renomeação recusada para não juntar salas diferentes.")
    for l in alvo:
        setattr(l, campo, novo)
    bulk_update_with_history(alvo, Local, [campo], default_change_reason="Renomeação de " + ("prédio" if campo == "predio" else "andar"))
    return len(alvo)


def ordenados(inventario):
    return sorted(inventario.locais.all(), key=chave_local)
