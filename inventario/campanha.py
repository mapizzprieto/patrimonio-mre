"""Inventário físico anual por unidade (SERE).

Fluxo: a CPAT abre a campanha do ano → cada unidade (inventariante) confere as salas sob sua
responsabilidade e envia o relatório → a CPAT processa (ou devolve) cada relatório, na ordem em que chegam.

Dois métodos de coleta, escolhidos pela CPAT por unidade:
  - sem lista ("cega"): o inventariante digita os números do que encontra e confirma o cadastro;
  - com lista: o inventariante vê os bens registrados em cada sala e marca encontrado / não encontrado.
Nos dois, bens fora da lista podem ser acrescentados e itens sem etiqueta descritos.

Cada relatório vira observações datadas:
  - positiva  (ENCONTRADO): o bem estava na sala, na data;
  - negativa  (NAO_ENCONTRADO): deveria estar na sala e não estava. Declarada no método com lista;
    deduzida no envio para os bens registrados em salas marcadas como conferidas e não lidos/marcados.
Salas não marcadas como conferidas não geram negativas.

Processamento (regras de colisão — os relatórios chegam e são processados em qualquer ordem):
  1. positiva mais recente que a última observação aplicada ao bem → atualiza local (e carga, salvo
     responsabilidade individual), estado e responsável informados, e limpa "não localizado";
  2. positiva mais antiga que a última observação aplicada → só registro, não altera nada;
  3. negativa → marca "não localizado" só se o bem continua registrado naquela sala e não há
     observação aplicada posterior; "não está em X" e "está em Y" não se contradizem;
  4. campos alterados no sistema depois da data da observação não são sobrescritos;
  5. ficam para decisão da CPAT (não aplicados automaticamente): bem que "não confere" com o cadastro,
     o mesmo número encontrado em outro relatório da campanha, em outra sala, com até 7 dias de diferença,
     números inexistentes, vagos ou baixados, e itens sem etiqueta.
"""
from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from .models import (Campanha, Local, Numero, Observacao, RelatorioUnidade, SalaConferida, Transito, Unidade,
                     Vinculo)
from .unidades import carga_sugerida

R = RelatorioUnidade.Situacao
O = Observacao.Tipo
JANELA_CONFLITO = timedelta(days=7)
MARCA_PROCESSAMENTO = "Inventário físico anual: "


# ---------------------------------------------------------------- campanha e relatório

def abrir_campanha(inventario, ano, *, por):
    if not inventario.usa_unidades:
        raise ValidationError("Este inventário não usa unidades.")
    if inventario.campanhas.filter(ano=ano).exists():
        raise ValidationError(f"A campanha de {ano} já existe.")
    return Campanha.objects.create(inventario=inventario, ano=ano, aberta_por=por)


def campanha_atual(inventario):
    return inventario.campanhas.filter(encerrada_em__isnull=True).order_by("-ano").first()


def iniciar_relatorio(campanha, unidade, *, por):
    if campanha.encerrada_em:
        raise ValidationError("Campanha encerrada.")
    if unidade.inventario_id != campanha.inventario_id:
        raise ValidationError("Unidade de outro inventário.")
    rel, _ = RelatorioUnidade.objects.get_or_create(
        campanha=campanha, unidade=unidade, defaults={"metodo": unidade.metodo, "iniciado_por": por})
    return rel


def _exigir_editavel(rel):
    if not rel.editavel:
        raise ValidationError("Este relatório já foi enviado à CPAT; não pode ser alterado.")


def salas(rel):
    return rel.unidade.locais.all()


def _sala_da_unidade(rel, local):
    if local.unidade_id != rel.unidade_id:
        raise ValidationError(f"A sala {local} não está sob responsabilidade da unidade {rel.unidade}.")


def esperados(local):
    """Bens ativos registrados na sala (o que deveria ser encontrado lá)."""
    return (Vinculo.objects.filter(local=local, data_baixa__isnull=True)
            .select_related("numero", "unidade").order_by("numero__numero"))


# ---------------------------------------------------------------- consulta de um número

def consultar(rel, numero):
    """Cadastro de um número no inventário, para o inventariante confirmar."""
    inv = rel.campanha.inventario
    n = Numero.objects.filter(inventario=inv, numero=numero).select_related("bem").first()
    if n is None:
        return {"situacao": "inexistente", "vinculo": None}
    if n.bem_id is None:
        return {"situacao": "vago", "vinculo": None}
    v = (Vinculo.objects.filter(numero=n).select_related("local", "unidade")
         .order_by("data_baixa", "-data_incorporacao").first())
    if v is None or v.data_baixa:
        return {"situacao": "baixado", "vinculo": v}
    return {"situacao": "ativo", "vinculo": v}


# ---------------------------------------------------------------- coleta

def _observacao_do_numero(rel, numero):
    return rel.observacoes.filter(numero=numero).exclude(tipo=O.SEM_ETIQUETA).first()


@transaction.atomic
def registrar(rel, local, numero, *, por, encontrado=True, confere=True, estado="", responsavel="", descricao=""):
    """Leitura (método sem lista) ou marcação (método com lista). Uma observação por número no relatório:
    registrar de novo substitui a anterior (ex.: o bem foi lido em outra sala)."""
    _exigir_editavel(rel)
    _sala_da_unidade(rel, local)
    if estado and estado not in Vinculo.Estado.values:
        raise ValidationError("Estado inválido.")
    info = consultar(rel, numero)
    obs = _observacao_do_numero(rel, numero) or Observacao(relatorio=rel, numero=numero)
    obs.local, obs.vinculo, obs.usuario, obs.momento = local, info["vinculo"], por, timezone.now()
    obs.tipo = O.ENCONTRADO if encontrado else O.NAO_ENCONTRADO
    obs.deduzida = False
    obs.confere = confere if encontrado else None
    obs.estado = estado if encontrado else ""
    obs.responsavel = responsavel.strip() if encontrado else ""
    obs.descricao = descricao.strip()
    obs.save()
    return obs


@transaction.atomic
def registrar_sem_etiqueta(rel, local, *, por, descricao, estado=""):
    _exigir_editavel(rel)
    _sala_da_unidade(rel, local)
    if not descricao.strip():
        raise ValidationError("Descreva o item sem etiqueta.")
    return Observacao.objects.create(relatorio=rel, local=local, tipo=O.SEM_ETIQUETA, descricao=descricao.strip(),
                                     estado=estado, usuario=por, momento=timezone.now())


def desfazer(obs):
    _exigir_editavel(obs.relatorio)
    if obs.deduzida:
        raise ValidationError("Negativas deduzidas não se desfazem; desmarque a sala como conferida.")
    obs.delete()


@transaction.atomic
def conferir_sala(rel, local, *, por, conferida=True):
    _exigir_editavel(rel)
    _sala_da_unidade(rel, local)
    if conferida:
        SalaConferida.objects.get_or_create(relatorio=rel, local=local, defaults={"usuario": por})
    else:
        rel.salas_conferidas.filter(local=local).delete()


def pendentes_na_sala(rel, local):
    """Bens registrados na sala ainda sem leitura/marcação neste relatório."""
    lidos = rel.observacoes.exclude(tipo=O.SEM_ETIQUETA).values("numero")
    return esperados(local).exclude(numero__numero__in=lidos)


# ---------------------------------------------------------------- envio, devolução

@transaction.atomic
def enviar(rel, *, por, chefe, supervisor, declaracao):
    _exigir_editavel(rel)
    if not chefe.strip() or not supervisor.strip():
        raise ValidationError("Informe o chefe da unidade e quem supervisionou o procedimento.")
    if not declaracao:
        raise ValidationError("Confirme que o supervisor é servidor público (não terceirizado nem estagiário).")
    if not rel.salas_conferidas.exists():
        raise ValidationError("Nenhuma sala foi marcada como conferida.")
    rel.observacoes.filter(deduzida=True).delete()
    novas = []
    for sc in rel.salas_conferidas.select_related("local"):
        for v in pendentes_na_sala(rel, sc.local):
            novas.append(Observacao(relatorio=rel, local=sc.local, tipo=O.NAO_ENCONTRADO, numero=v.numero.numero,
                                    vinculo=v, deduzida=True, usuario=por, momento=sc.momento))
    Observacao.objects.bulk_create(novas)
    rel.chefe, rel.supervisor = chefe.strip(), supervisor.strip()
    rel.enviado_por, rel.enviado_em, rel.situacao = por, timezone.now(), R.ENVIADO
    rel.save()
    return len(novas)


def devolver(rel, *, por, motivo):
    if rel.situacao != R.ENVIADO:
        raise ValidationError("Só relatórios enviados e ainda não processados podem ser devolvidos.")
    if not motivo.strip():
        raise ValidationError("Informe o motivo da devolução; a unidade verá esta mensagem.")
    rel.situacao, rel.devolucao = R.DEVOLVIDO, motivo.strip()
    rel.save()


# ---------------------------------------------------------------- resumo (relatório e compliance)

def resumo(rel):
    obs = rel.observacoes
    total_salas = rel.unidade.locais.count()
    conferidas = rel.salas_conferidas.count()
    pos = obs.filter(tipo=O.ENCONTRADO)
    momentos = list(obs.filter(deduzida=False).order_by("momento").values_list("momento", flat=True))
    horas = (momentos[-1] - momentos[0]).total_seconds() / 3600 if len(momentos) > 1 else 0
    return {
        "salas": total_salas, "conferidas": conferidas, "nao_conferidas": total_salas - conferidas,
        "encontrados": pos.count(),
        "nao_conferem": pos.filter(confere=False).count(),
        "outras_salas": pos.filter(vinculo__isnull=False).exclude(vinculo__local=F("local")).count(),
        "nao_encontrados": obs.filter(tipo=O.NAO_ENCONTRADO).count(),
        "nao_encontrados_declarados": obs.filter(tipo=O.NAO_ENCONTRADO, deduzida=False).count(),
        "sem_etiqueta": obs.filter(tipo=O.SEM_ETIQUETA).count(),
        "sem_cadastro": pos.filter(vinculo__isnull=True).count(),
        "registros": len(momentos), "horas": horas,
        "por_hora": round(len(momentos) / horas) if horas >= 0.25 else None,
    }


# ---------------------------------------------------------------- processamento pela CPAT

def _campos_alterados_depois(v, momento):
    """Campos do vínculo alterados no sistema depois de 'momento' (pelo histórico)."""
    regs = list(v.history.filter(history_date__gt=momento).order_by("history_date"))
    if not regs:
        return set()
    anterior = v.history.filter(history_date__lte=momento).order_by("-history_date").first()
    campos, base = set(), anterior
    for r in regs:
        # sem registro anterior, o primeiro é a criação: não conta como alteração. Alterações feitas pelo
        # próprio processamento de relatórios também não contam: a precedência entre observações é dada
        # pela data da última observação aplicada (regras 1 e 2).
        if base is not None and not (r.history_change_reason or "").startswith(MARCA_PROCESSAMENTO):
            campos |= {c.field for c in r.diff_against(base).changes}
        base = r
    return campos


def _outros_positivos(rel):
    """{vinculo_id: [observações positivas do mesmo bem em outros relatórios enviados/processados da campanha]}"""
    ids = rel.observacoes.filter(vinculo__isnull=False).values("vinculo_id")
    outros = (Observacao.objects.filter(relatorio__campanha=rel.campanha, tipo=O.ENCONTRADO, vinculo_id__in=ids,
                                        relatorio__situacao__in=[R.ENVIADO, R.PROCESSADO])
              .exclude(relatorio=rel).select_related("relatorio__unidade", "local"))
    d = defaultdict(list)
    for o in outros:
        d[o.vinculo_id].append(o)
    return d


def previa(rel, *, carga_acompanha=True):
    """Classifica cada observação sem alterar nada. Devolve {categoria: [(obs, detalhe)]}."""
    cat = defaultdict(list)
    outros = _outros_positivos(rel)
    obs_qs = rel.observacoes.select_related("vinculo__local__unidade", "vinculo__unidade", "vinculo__numero",
                                            "local__unidade").order_by("local__predio", "local__andar",
                                                                       "local__sala", "numero")
    for o in obs_qs:
        v = o.vinculo
        if o.tipo == O.SEM_ETIQUETA:
            cat["sem_etiqueta"].append((o, candidatos_sem_etiqueta(rel, o)))
            continue
        if o.tipo == O.ENCONTRADO:
            if v is None or v.data_baixa:
                cat["sem_cadastro"].append((o, consultar(rel, o.numero)["situacao"]))
                continue
            if o.confere is False:
                cat["nao_confere"].append((o, None))
                continue
            perto = [x for x in outros.get(v.pk, []) if x.local_id != o.local_id
                     and abs(x.momento - o.momento) <= JANELA_CONFLITO]
            if perto:
                cat["dois_lugares"].append((o, perto))
                continue
            if v.ultima_observacao_em and o.momento <= v.ultima_observacao_em:
                cat["antigas"].append((o, v.ultima_observacao_relatorio))
                continue
            mud = _mudancas(o, v, carga_acompanha)
            cat["atualizar" if mud else "confirmados"].append((o, mud))
        else:  # NAO_ENCONTRADO
            if v is None or v.data_baixa:
                cat["ignoradas"].append((o, "bem baixado"))
            elif v.local_id != o.local_id:
                cat["ignoradas"].append((o, f"já registrado em {v.local or 'outro lugar'}"))
            elif v.ultima_observacao_em and v.ultima_observacao_em >= o.momento:
                cat["ignoradas"].append((o, "há observação aplicada mais recente"))
            else:
                achado = [x for x in outros.get(v.pk, []) if x.momento >= o.momento - JANELA_CONFLITO]
                cat["nao_localizar"].append((o, achado))
    return cat


def _mudancas(o, v, carga_acompanha):
    """[(campo, de, para)] que a observação positiva aplicaria, respeitando a regra 4."""
    bloqueados = _campos_alterados_depois(v, o.momento)
    mud = []
    if o.local_id != v.local_id and "local" not in bloqueados:
        mud.append(("local", v.local, o.local))
        if carga_acompanha and "unidade" not in bloqueados:
            v_tmp_unidade = carga_sugerida(v, o.local)
            if v_tmp_unidade != v.unidade_id:
                mud.append(("unidade", v.unidade, o.local.unidade))
    if o.estado and o.estado != v.estado and "estado" not in bloqueados:
        mud.append(("estado", v.get_estado_display() or "—", dict(Vinculo.Estado.choices)[o.estado]))
    if o.responsavel and o.responsavel != v.responsavel and "responsavel" not in bloqueados:
        mud.append(("responsavel", v.responsavel or "—", o.responsavel))
    if v.nao_localizado_desde:
        mud.append(("nao_localizado", f"desde {v.nao_localizado_desde:%d/%m/%Y}", "localizado"))
    return mud


def candidatos_sem_etiqueta(rel, obs, limite=5):
    """Bens não localizados cuja descrição tem palavras em comum com o item sem etiqueta."""
    palavras = [p for p in obs.descricao.split() if len(p) >= 4][:6]
    if not palavras:
        return []
    q = Q()
    for p in palavras:
        q |= Q(descricao__semacento=p)
    return list(Vinculo.objects.filter(numero__inventario=rel.campanha.inventario, data_baixa__isnull=True,
                                       nao_localizado_desde__isnull=False).filter(q)
                .select_related("numero", "local")[:limite])


@transaction.atomic
def processar(rel, *, por, carga_acompanha=True, aplicar_ids=()):
    """Aplica o relatório ao inventário. 'aplicar_ids': observações das categorias de decisão manual
    (não confere, dois lugares) que a CPAT decidiu aplicar mesmo assim."""
    if rel.situacao != R.ENVIADO:
        raise ValidationError("Só relatórios enviados podem ser processados.")
    cat = previa(rel, carga_acompanha=carga_acompanha)
    aplicar_ids = {int(i) for i in aplicar_ids}
    contagem = defaultdict(int)
    desfechos = []

    def aplicar_positiva(o):
        v = Vinculo.objects.select_for_update().get(pk=o.vinculo_id)
        for campo, _de, para in _mudancas(o, v, carga_acompanha):
            if campo == "local":
                v.local = para
            elif campo == "unidade":
                v.unidade = para
            elif campo == "estado":
                v.estado = o.estado
            elif campo == "responsavel":
                v.responsavel = o.responsavel
        v.nao_localizado_desde, v.nao_localizado_relatorio = None, None
        v.ultima_observacao_em, v.ultima_observacao_relatorio = o.momento, rel
        v._change_reason = f"{MARCA_PROCESSAMENTO}{rel.campanha.ano} – {rel.unidade}"
        v.save()

    em_transito = set(Transito.objects.filter(situacao=Transito.Situacao.EM_TRANSITO).values_list("vinculo_id", flat=True))

    for chave in ("atualizar", "confirmados"):
        for o, _ in cat[chave]:
            if o.vinculo_id in em_transito:
                desfechos.append((o, "não aplicada: bem em trânsito"))
                contagem["em_transito"] += 1
                continue
            aplicar_positiva(o)
            desfechos.append((o, "aplicada"))
            contagem[chave] += 1
    for chave in ("nao_confere", "dois_lugares"):
        for o, _ in cat[chave]:
            if o.pk in aplicar_ids and o.vinculo_id in em_transito:
                desfechos.append((o, "não aplicada: bem em trânsito"))
                contagem["em_transito"] += 1
            elif o.pk in aplicar_ids:
                aplicar_positiva(o)
                desfechos.append((o, "aplicada por decisão da CPAT"))
                contagem[chave + "_aplicadas"] += 1
            else:
                desfechos.append((o, "não aplicada (decisão da CPAT)"))
                contagem[chave] += 1
    for o, _ in cat["nao_localizar"]:
        if o.vinculo_id in em_transito:
            desfechos.append((o, "não aplicada: bem em trânsito"))
            contagem["em_transito"] += 1
            continue
        v = Vinculo.objects.select_for_update().get(pk=o.vinculo_id)
        v.nao_localizado_desde, v.nao_localizado_relatorio = o.momento.date(), rel
        v._change_reason = f"{MARCA_PROCESSAMENTO}{rel.campanha.ano} – {rel.unidade} (não localizado)"
        v.save()
        desfechos.append((o, "marcado como não localizado"))
        contagem["nao_localizar"] += 1
    for chave, rotulo in (("antigas", "ignorada: há observação mais recente"), ("ignoradas", "ignorada"),
                          ("sem_cadastro", "para análise da CPAT"), ("sem_etiqueta", "para análise da CPAT")):
        for o, _ in cat[chave]:
            desfechos.append((o, rotulo))
            contagem[chave] += 1
    for o, d in desfechos:
        o.desfecho = d
    Observacao.objects.bulk_update([o for o, _ in desfechos], ["desfecho"])
    rel.situacao, rel.processado_por, rel.processado_em = R.PROCESSADO, por, timezone.now()
    rel.resultado = dict(contagem)
    rel.save()
    return dict(contagem)


# ---------------------------------------------------------------- painel

def painel(inventario, anos=4):
    """Linhas por unidade ativa: salas, bens nas salas, método e situação do relatório em cada ano."""
    camps = list(inventario.campanhas.order_by("-ano")[:anos])
    rels = defaultdict(dict)
    for r in RelatorioUnidade.objects.filter(campanha__in=camps).select_related("campanha"):
        rels[r.unidade_id][r.campanha.ano] = r
    us = (inventario.unidades.filter(ativa=True)
          .annotate(n_salas=Count("locais", distinct=True),
                    n_bens=Count("locais__vinculos", filter=Q(locais__vinculos__data_baixa__isnull=True)))
          .order_by("sigla"))
    linhas = []
    for u in us:
        linhas.append({"u": u, "anos": [rels[u.pk].get(c.ano) for c in camps]})
    return camps, linhas
