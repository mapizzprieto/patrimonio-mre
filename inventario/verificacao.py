"""Verificação física: coleta, listas, cruzamento, encerramento e aplicação dos resultados.

Listas (numeração usada nas telas e no relatório):
  1. Ativos encontrados
  2. Baixados encontrados (reincorporação pendente)
  3. Ativos não encontrados
  4. Sem etiqueta (os não identificados = incorporação pendente)
  5. Mesma etiqueta em itens diferentes
  6. Não condizentes com a descrição
  7. Etiqueta de outro inventário (número vago, inexistente ou marcado pelo operador)

Uma leitura com "não confere" ainda não resolvida não conta como encontrada nem como não encontrada:
fica só na lista 6 até alguém decidir se é ou não o bem registrado.
"""
import re
import unicodedata
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import FuncaoPosto, Leitura, Local, SemEtiqueta, Verificacao, Vinculo

R = Leitura.Resultado
D = Leitura.Desfecho

TITULOS = {
    1: "Ativos encontrados",
    2: "Baixados encontrados",
    3: "Ativos não encontrados",
    4: "Bens sem etiqueta",
    5: "Mesma etiqueta em itens diferentes",
    6: "Não condizentes com a descrição",
    7: "Etiqueta de outro inventário",
}


def _exigir_aberta(verif):
    if not verif.aberta:
        raise ValidationError("A verificação está encerrada.")


# ---------------------------------------------------------------- abertura e locais

@transaction.atomic
def abrir(*, inventario, usuario, observacoes="", tipo=Verificacao.Tipo.COMPLETO):
    if tipo == Verificacao.Tipo.COMPLETO and inventario.verificacoes.filter(
            situacao=Verificacao.Situacao.ANDAMENTO, tipo=Verificacao.Tipo.COMPLETO).exists():
        raise ValidationError("Já existe um inventário físico em andamento neste inventário.")
    return Verificacao.objects.create(inventario=inventario, aberta_por=usuario, observacoes=observacoes, tipo=tipo)


def obter_local(*, inventario, predio="", andar="", sala):
    """Sala existente ou nova; prédio, andar e sala equivalentes aos já cadastrados reaproveitam a grafia existente."""
    from .locais import criar_local
    if not (sala or "").strip():
        raise ValidationError("Informe ao menos a sala.")
    return criar_local(inventario, predio, andar, sala)


# ---------------------------------------------------------------- coleta

def _classificar(inventario, numero):
    num = inventario.numeros.filter(numero=numero).first()
    if num is None:
        return R.INEXISTENTE, None
    if num.bem_id is None:
        return R.VAGO, None
    v = num.vinculos.order_by("-data_incorporacao", "-pk").first()
    if v is None:
        return R.INEXISTENTE, None
    return (R.BAIXADO if v.data_baixa and v.data_baixa <= date.today() else R.ATIVO), v


def _aplicar_parcial(leitura, *, local, estado, responsavel):
    """Verificação parcial: corrige na hora local, estado e responsável do bem lido (manual 3.1.3: sem
    necessidade de comunicação). Guarda o antes/depois na leitura para permitir desfazer."""
    if leitura.vinculo_id is None or leitura.resultado != R.ATIVO or leitura.duplicata_de_id:
        return
    v = Vinculo.objects.select_for_update().select_related("numero__inventario").get(pk=leitura.vinculo_id)
    if v.em_transito():  # bem em trânsito não se altera: a leitura fica registrada, sem correção
        return
    alt = dict(leitura.alteracoes or {})
    novos = {"local_id": local.pk if local else None, "estado": estado, "responsavel": (responsavel or "").strip()}
    rotulo = {"local_id": lambda x: str(Local.objects.get(pk=x)) if x else "—", "estado": lambda x: dict(Vinculo.Estado.choices).get(x, "—"),
              "responsavel": lambda x: x or "—"}
    mudou = []
    for campo, valor in novos.items():
        if not valor or getattr(v, campo) == valor:
            continue
        antes = alt[campo]["antes"] if campo in alt else getattr(v, campo)
        alt[campo] = {"antes": antes, "depois": valor, "antes_txt": rotulo[campo](antes), "depois_txt": rotulo[campo](valor)}
        setattr(v, campo, valor)
        mudou.append(campo)
    if "local_id" in mudou and v.numero.inventario.usa_unidades:
        # SERE: a carga acompanha a sala (salvo responsabilidade individual), como no inventário anual
        from .unidades import carga_sugerida
        nova = carga_sugerida(v, v.local)
        if nova != v.unidade_id:
            from .models import Unidade
            antes = alt["unidade_id"]["antes"] if "unidade_id" in alt else v.unidade_id
            sig = lambda x: Unidade.objects.get(pk=x).sigla if x else "—"
            alt["unidade_id"] = {"antes": antes, "depois": nova, "antes_txt": sig(antes), "depois_txt": sig(nova)}
            v.unidade_id = nova
            mudou.append("unidade_id")
    if v.nao_localizado_desde:  # foi visto: deixa de estar "não localizado"
        antes = v.nao_localizado_desde.isoformat()
        alt["nao_localizado_desde"] = {"antes": antes, "depois": None, "antes_txt": f"não localizado desde {v.nao_localizado_desde:%d/%m/%Y}",
                                       "depois_txt": "localizado"}
        v.nao_localizado_desde = None
        mudou.append("nao_localizado_desde")
    if mudou:
        v._change_reason = f"Verificação parcial de {leitura.verificacao.aberta_em:%d/%m/%Y}"
        v.save()
        leitura.alteracoes = alt
        leitura.save(update_fields=["alteracoes"])


def _reverter_parcial(leitura):
    """Desfaz no bem o que a leitura alterou, campo a campo, se ninguém mudou o campo depois."""
    if not leitura.alteracoes or leitura.vinculo_id is None:
        return
    v = Vinculo.objects.select_for_update().get(pk=leitura.vinculo_id)
    if v.em_transito():
        return
    for campo, a in leitura.alteracoes.items():
        if getattr(v, campo) == a["depois"]:
            antes = a["antes"]
            if campo == "nao_localizado_desde" and antes:
                from datetime import date
                antes = date.fromisoformat(antes)
            setattr(v, campo, antes)
    v._change_reason = "Leitura de verificação parcial desfeita"
    v.save()
    leitura.alteracoes = None
    leitura.save(update_fields=["alteracoes"])


@transaction.atomic
def registrar_leitura(*, verificacao, local, numero, usuario, estado="", decisao=None, responsavel="",
                      atualizar_local=True):
    """Registra a leitura de um número numa sala.

    Se o número já foi lido nesta verificação e `decisao` não foi informada, nada é gravado e a função
    devolve ("ja_lido", leitura_anterior) para a tela perguntar ao operador:
      decisao="mesmo"  -> é o mesmo bem (atualiza sala/estado da leitura anterior);
      decisao="outro"  -> é outro item com a mesma etiqueta (lista 5).
    Devolve (situacao, leitura).
    """
    _exigir_aberta(verificacao)
    if local is None and not verificacao.parcial:
        raise ValidationError("Escolha o local.")
    if local is not None and local.inventario_id != verificacao.inventario_id:
        raise ValidationError("Local de outro inventário.")
    aplicar = {"local": local if atualizar_local else None, "estado": estado, "responsavel": responsavel}
    anterior = verificacao.leituras.select_for_update().filter(numero=numero, duplicata_de__isnull=True).first()
    if anterior and decisao is None:
        return "ja_lido", anterior
    if anterior and decisao == "mesmo":
        anterior.local, anterior.usuario = local, usuario
        if estado:
            anterior.estado_observado = estado
        anterior.save()
        if verificacao.parcial:
            _aplicar_parcial(anterior, **aplicar)
        return "atualizado", anterior
    resultado, vinculo = _classificar(verificacao.inventario, numero)
    leitura = Leitura.objects.create(
        verificacao=verificacao, local=local, numero=numero, vinculo=vinculo, resultado=resultado,
        estado_observado=estado, usuario=usuario,
        outro_inventario=resultado in (R.VAGO, R.INEXISTENTE),
        duplicata_de=anterior if (anterior and decisao == "outro") else None,
    )
    if verificacao.parcial:
        _aplicar_parcial(leitura, **aplicar)
        leitura.refresh_from_db()
    return ("duplicata" if leitura.duplicata_de_id else "ok"), leitura


@transaction.atomic
def registrar_observacoes(leitura, texto):
    """Altera ou acrescenta texto ao campo Observações do bem lido. Na verificação parcial vale na hora
    (com desfazer); no inventário completo, ao aplicar os resultados."""
    _exigir_aberta(leitura.verificacao)
    if leitura.vinculo_id is None or leitura.resultado != R.ATIVO or leitura.nao_confere or leitura.duplicata_de_id:
        raise ValidationError("Só é possível registrar observações de um bem ativo reconhecido na leitura.")
    texto = (texto or "").strip()
    leitura.observacoes = texto
    leitura.save(update_fields=["observacoes"])
    if not leitura.verificacao.parcial:
        return
    v = Vinculo.objects.select_for_update().get(pk=leitura.vinculo_id)
    if v.em_transito():
        raise ValidationError(Vinculo.MSG_EM_TRANSITO)
    alt = dict(leitura.alteracoes or {})
    antes = alt["observacoes"]["antes"] if "observacoes" in alt else v.observacoes
    if texto == antes:
        alt.pop("observacoes", None)
    else:
        resumo = lambda x: (x[:60] + "…") if len(x) > 60 else (x or "—")
        alt["observacoes"] = {"antes": antes, "depois": texto, "antes_txt": resumo(antes), "depois_txt": resumo(texto)}
    if v.observacoes != texto:
        v.observacoes = texto
        v._change_reason = f"Verificação parcial de {leitura.verificacao.aberta_em:%d/%m/%Y}"
        v.save()
    leitura.alteracoes = alt or None
    leitura.save(update_fields=["alteracoes"])


@transaction.atomic
def desfazer_leitura(leitura):
    _exigir_aberta(leitura.verificacao)
    if leitura.duplicatas.exists():
        raise ValidationError("Há leituras marcadas como mesma etiqueta desta; desfaça-as antes.")
    _reverter_parcial(leitura)
    leitura.delete()


@transaction.atomic
def marcar_nao_confere(leitura, descricao_observada):
    _exigir_aberta(leitura.verificacao)
    _reverter_parcial(leitura)  # o item lido não é o bem registrado: não mexer no bem
    if leitura.vinculo_id is None:
        raise ValidationError("Este número não corresponde a um bem do inventário.")
    leitura.nao_confere, leitura.descricao_observada, leitura.desfecho = True, descricao_observada.strip(), ""
    leitura.resolvido = False
    leitura.save()


@transaction.atomic
def marcar_outro_inventario(leitura, inventario_etiqueta=None):
    _exigir_aberta(leitura.verificacao)
    _reverter_parcial(leitura)
    if inventario_etiqueta is not None and inventario_etiqueta.pk == leitura.verificacao.inventario_id:
        raise ValidationError("Indique um inventário diferente do que está sendo verificado.")
    leitura.outro_inventario, leitura.inventario_etiqueta = True, inventario_etiqueta
    leitura.save()


def registrar_sem_etiqueta(*, verificacao, local, descricao, usuario, estado="", origem_leitura=None):
    _exigir_aberta(verificacao)
    if not descricao.strip():
        raise ValidationError("Descreva o bem.")
    if local is None and not verificacao.parcial:
        raise ValidationError("Escolha o local.")
    return SemEtiqueta.objects.create(verificacao=verificacao, local=local, descricao=descricao.strip(),
                                      estado=estado, usuario=usuario, origem_leitura=origem_leitura)


# ---------------------------------------------------------------- resolução das listas

def resolver_nao_confere(leitura, *, e_o_bem, nota=""):
    _exigir_aberta(leitura.verificacao)
    leitura.desfecho = D.E_O_BEM if e_o_bem else D.NAO_E_O_BEM
    leitura.resolvido, leitura.resolucao = True, nota.strip()
    leitura.save()


def resolver(item, nota):
    """Resolução genérica (listas 2, 5, 7 e itens da lista 4): registra o que foi feito."""
    _exigir_aberta(item.verificacao)
    if not nota.strip():
        raise ValidationError("Descreva a resolução.")
    item.resolvido, item.resolucao = True, nota.strip()
    item.save()


def reabrir_item(item):
    _exigir_aberta(item.verificacao)
    item.resolvido, item.resolucao = False, ""
    if isinstance(item, Leitura) and item.nao_confere:
        item.desfecho = ""
    item.save()


@transaction.atomic
def separar_duplicata(leitura, *, descricao, usuario):
    """Lista 5: a etiqueta foi retirada do item desta leitura, que passa à lista de sem etiqueta."""
    if leitura.duplicata_de_id is None:
        raise ValidationError("Esta leitura não é uma duplicata.")
    se = registrar_sem_etiqueta(verificacao=leitura.verificacao, local=leitura.local, descricao=descricao,
                                usuario=usuario, estado=leitura.estado_observado, origem_leitura=leitura)
    leitura.resolvido, leitura.resolucao = True, f"Etiqueta retirada; item passou à lista de sem etiqueta: {se.descricao}"
    leitura.save()
    return se


@transaction.atomic
def identificar(sem_etiqueta, vinculo):
    """Cruzamento 3×4: o item sem etiqueta é o bem não encontrado `vinculo` (precisa de nova etiqueta)."""
    _exigir_aberta(sem_etiqueta.verificacao)
    verif = sem_etiqueta.verificacao
    if verif.parcial:
        lidos = set(verif.leituras.values_list("vinculo_id", flat=True))
        if vinculo.numero.inventario_id != verif.inventario_id or vinculo.data_baixa or vinculo.pk in lidos:
            raise ValidationError("Indique um bem ativo deste inventário que não tenha sido lido nesta verificação.")
    elif not listas(verif)[3].filter(pk=vinculo.pk).exists():
        raise ValidationError("Este bem não está na lista de não encontrados.")
    sem_etiqueta.vinculo_identificado = vinculo
    sem_etiqueta.resolvido = True
    sem_etiqueta.resolucao = f"Identificado como nº {vinculo.numero.numero} (precisa de nova etiqueta)."
    sem_etiqueta.save()


def desfazer_identificacao(sem_etiqueta):
    _exigir_aberta(sem_etiqueta.verificacao)
    sem_etiqueta.vinculo_identificado = None
    sem_etiqueta.resolvido, sem_etiqueta.resolucao = False, ""
    sem_etiqueta.save()


# ---------------------------------------------------------------- listas

def listas(verif):
    """Devolve {1: ..., 7: ...} como consultas (querysets), para funcionar com inventários grandes:
    leituras (1, 2, 5, 6, 7), vínculos (3) e itens sem etiqueta (4)."""
    base = verif.leituras.select_related("local", "vinculo__bem__conta", "vinculo__numero", "vinculo__local",
                                         "inventario_etiqueta__posto", "duplicata_de__local", "usuario")
    principais = base.filter(duplicata_de__isnull=True)
    valida = Q(outro_inventario=False) & (Q(nao_confere=False) | Q(desfecho=D.E_O_BEM))
    l1 = principais.filter(resultado=R.ATIVO).filter(valida)
    l2 = principais.filter(resultado=R.BAIXADO).filter(valida)
    l5 = base.filter(duplicata_de__isnull=False)
    l6 = base.filter(nao_confere=True)
    l7 = base.filter(outro_inventario=True)
    sem = verif.sem_etiqueta.select_related("local", "vinculo_identificado__numero", "usuario")
    if verif.parcial:  # verificação parcial não tem "não encontrados"
        return {1: l1, 2: l2, 3: Vinculo.objects.none(), 4: sem, 5: l5, 6: l6, 7: l7}
    hoje = date.today()
    # NOT IN com NULL na subconsulta excluiria tudo: as subconsultas filtram nulos explicitamente
    encontrados = l1.filter(vinculo__isnull=False).values("vinculo_id")
    em_analise = verif.leituras.filter(nao_confere=True, desfecho="", vinculo__isnull=False).values("vinculo_id")
    identificados = verif.sem_etiqueta.filter(vinculo_identificado__isnull=False).values("vinculo_identificado_id")
    l3 = (Vinculo.objects.filter(numero__inventario=verif.inventario, data_incorporacao__lte=hoje)
          .filter(Q(data_baixa__isnull=True) | Q(data_baixa__gt=hoje))
          .exclude(pk__in=encontrados).exclude(pk__in=em_analise).exclude(pk__in=identificados)
          .select_related("numero", "local", "bem__conta").order_by("numero__numero"))
    return {1: l1, 2: l2, 3: l3, 4: sem, 5: l5, 6: l6, 7: l7}


def contagens(ls, parcial=False):
    titulos = dict(TITULOS)
    if parcial:
        titulos.pop(3)
        titulos[1] = "Bens verificados"
    return {n: {"titulo": t, "total": ls[n].count(),
                "pendentes": ls[n].filter(resolvido=False).count() if n in (2, 4, 5, 6, 7) else None}
            for n, t in titulos.items()}


_STOP = {"de", "da", "do", "das", "dos", "com", "para", "por", "em", "e", "a", "o", "x", "cor", "tipo"}


def _palavras(texto):
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return {p for p in re.findall(r"[a-z0-9]+", t) if len(p) >= 3 and p not in _STOP}


def candidatos(nao_encontrados):
    """Pré-processa os não encontrados para várias chamadas de sugestoes() (evita refazer 48 mil vezes)."""
    return [(v, _palavras(v.descricao)) for v in nao_encontrados]


def sugestoes(sem_etiqueta, nao_encontrados, n=3):
    """Bens não encontrados mais parecidos com o item sem etiqueta: palavras em comum na descrição,
    com bônus se o último local conhecido do bem é a sala onde o item foi encontrado.
    `nao_encontrados`: vínculos ou o resultado de candidatos()."""
    alvo = _palavras(sem_etiqueta.descricao)
    pontuados = []
    for item in nao_encontrados:
        v, palavras = item if isinstance(item, tuple) else (item, _palavras(item.descricao))
        comuns = alvo & palavras
        if comuns:
            pontos = len(comuns) + (2 if v.local_id and v.local_id == sem_etiqueta.local_id else 0)
            pontuados.append((pontos, v.numero.numero, v))
    pontuados.sort(key=lambda t: (-t[0], t[1]))
    return [v for _, _, v in pontuados[:n]]


# ---------------------------------------------------------------- encerramento e relatório

def signatarios(inventario, em=None):
    """Quem assina: chefe do posto; em inventário que não é de residência também o chefe da administração
    e o gestor patrimonial. Nomes vêm das funções registradas no posto (vazio se não houver)."""
    em = em or date.today()
    F = FuncaoPosto.Funcao
    funcoes = [F.CHEFE] if inventario.residencia else [F.CHEFE, F.CHEFE_ADMINISTRACAO, F.GESTOR_PATRIMONIAL]
    saida = []
    for fn in funcoes:
        titular = (inventario.posto.funcoes.filter(funcao=fn, inicio__lte=em)
                   .filter(Q(fim__isnull=True) | Q(fim__gte=em)).order_by("-inicio").first())
        saida.append({"funcao": F(fn).label, "nome": titular.nome if titular else ""})
    return saida


def _retrato(verif, ls):
    def lt(l):
        v = l.vinculo
        return {"numero": l.numero, "local": str(l.local), "descricao": v.descricao if v else "",
                "estado": l.get_estado_observado_display() or "", "observado": l.descricao_observada,
                "inventario_etiqueta": str(l.inventario_etiqueta or ""), "resultado": l.get_resultado_display(),
                "desfecho": l.get_desfecho_display() if l.desfecho else "", "resolvido": l.resolvido,
                "resolucao": l.resolucao, "duplicata_de_local": str(l.duplicata_de.local) if l.duplicata_de_id else ""}
    return {
        "inventario": str(verif.inventario), "moeda": verif.inventario.moeda,
        "aberta_em": timezone.localtime(verif.aberta_em).isoformat(),
        "encerrada_em": timezone.localtime(timezone.now()).isoformat(),
        "signatarios": signatarios(verif.inventario),
        "listas": {
            "1": [lt(l) for l in ls[1]], "2": [lt(l) for l in ls[2]],
            "3": [{"numero": v.numero.numero, "descricao": v.descricao, "local": v.onde, "conta": v.bem.conta.codigo if v.bem.conta_id else ""}
                  for v in ls[3]],
            "4": [{"local": str(s.local), "descricao": s.descricao, "estado": s.get_estado_display() or "",
                   "identificado": s.vinculo_identificado.numero.numero if s.vinculo_identificado_id else None,
                   "resolvido": s.resolvido, "resolucao": s.resolucao} for s in ls[4]],
            "5": [lt(l) for l in ls[5]], "6": [lt(l) for l in ls[6]], "7": [lt(l) for l in ls[7]],
        },
        "titulos": {str(k): v for k, v in TITULOS.items()},
    }


@transaction.atomic
def encerrar(verif, usuario):
    _exigir_aberta(verif)
    ls = listas(verif)
    verif.relatorio = None if verif.parcial else _retrato(verif, ls)
    verif.situacao = Verificacao.Situacao.ENCERRADA
    verif.encerrada_em, verif.encerrada_por = timezone.now(), usuario
    verif.save()
    return verif


@transaction.atomic
def aplicar_resultados(verif, usuario):
    """Atualiza local, estado e observações dos bens encontrados (lista 1) conforme a verificação. Uma vez só."""
    if verif.parcial:
        raise ValidationError("Na verificação parcial as correções são aplicadas a cada leitura.")
    if verif.aberta:
        raise ValidationError("Encerre a verificação antes de aplicar os resultados.")
    if verif.resultados_aplicados_em:
        raise ValidationError("Os resultados desta verificação já foram aplicados.")
    alterados = 0
    for l in listas(verif)[1]:
        v = Vinculo.objects.select_for_update().get(pk=l.vinculo_id)
        if v.em_transito():  # alterações de bem em trânsito não são aplicadas
            continue
        mudou = False
        if v.local_id != l.local_id:
            v.local_id, mudou = l.local_id, True
        if l.estado_observado and v.estado != l.estado_observado:
            v.estado, mudou = l.estado_observado, True
        if l.observacoes is not None and v.observacoes != l.observacoes:
            v.observacoes, mudou = l.observacoes, True
        if mudou:
            v._change_reason = f"Verificação física de {verif.aberta_em:%d/%m/%Y}"
            v.save()
            alterados += 1
    verif.resultados_aplicados_em = timezone.now()
    verif.save()
    return alterados
