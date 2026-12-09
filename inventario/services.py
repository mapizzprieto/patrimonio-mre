"""Operações de movimentação. Toda mudança que envolve mais de um registro passa por aqui,
dentro de uma transação, para que as regras valham juntas ou nenhuma seja gravada."""
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Bem, Inventario, Numero, Transito, Vinculo

Forma = Vinculo.Forma
Motivo = Vinculo.Motivo


def _carga_pela_sala(v):
    """Em inventários com unidades, o bem que entra numa sala fica, por padrão, com a carga da unidade da sala."""
    if isinstance(v, Vinculo) and v.unidade_id is None and v.local_id and v.local.unidade_id:
        v.unidade_id = v.local.unidade_id
    return v


def _salvar(obj):
    _carga_pela_sala(obj)
    obj.full_clean()
    obj.save()
    return obj


def _exigir_expediente(expediente):
    if not (expediente or "").strip():
        raise ValidationError("Toda incorporação e toda baixa exigem expediente.")


def _exigir_conta(inventario, conta):
    """Conta SIAFI é obrigatória, exceto em bens de terceiros (Manual de Patrimônio e Inventário, versão 2022, item 6.2.2)."""
    if conta is None and not inventario.terceiros:
        raise ValidationError("Informe a conta SIAFI.")


def _atribuir_numero(inventario, bem, numero_vago=None):
    """Próximo número livre do inventário ou, se indicado, um número vago (o uso do vago deve constar do
    expediente de incorporação)."""
    if numero_vago is None:
        return _salvar(Numero(inventario=inventario, numero=inventario.proximo_numero(), bem=bem))
    num = Numero.objects.select_for_update().get(pk=numero_vago.pk)
    if num.inventario_id != inventario.pk:
        raise ValidationError("O número vago é de outro inventário.")
    if not num.vago:
        raise ValidationError(f"O número {num.numero} não está vago.")
    num.bem = bem
    return _salvar(num)


@transaction.atomic
def incorporar(*, inventario, conta, data, expediente, forma, descricao, valor_inicial=None, estado="",
               localizacao="", responsavel="", observacoes="", data_incorporacao_original=None,
               numero_vago=None, local=None, conjunto=False):
    """Incorpora um bem novo (compra, doação, outra). Cria o bem, o número e o vínculo."""
    _exigir_expediente(expediente)
    if forma in (Forma.TRANSFERENCIA, Forma.REINCORPORACAO):
        raise ValidationError("Use transferir() ou reincorporar().")
    _exigir_conta(inventario, conta)
    bem = _salvar(Bem(conta=conta, data_incorporacao_original=data_incorporacao_original, conjunto=bool(conjunto)))
    numero = _atribuir_numero(inventario, bem, numero_vago)
    return _salvar(Vinculo(
        bem=bem, numero=numero, forma_incorporacao=forma, data_incorporacao=data,
        expediente_incorporacao=expediente, valor_inicial=valor_inicial, descricao=descricao, estado=estado,
        localizacao=localizacao, responsavel=responsavel, observacoes=observacoes, local=local,
    ))


CAMPOS_ITEM = {"descricao", "valor_inicial", "estado", "localizacao", "responsavel", "observacoes",
               "data_incorporacao_original", "local"}


@transaction.atomic
def incorporar_lote(*, inventario, conta, data, expediente, forma, itens=None, quantidade=None, conjunto=False,
                    **comuns):
    """Incorporação em lote (ex.: compra de 1.000 computadores) numa única transação.

    Os bens recebem números consecutivos a partir do próximo livre do inventário.
    `comuns`: valores iguais para todos (descricao, valor_inicial, estado, localizacao, ...).
    `itens`: lista de dicionários com o que varia por bem (ex.: descrição com nº de série); cada item
    sobrepõe os comuns. Alternativamente, `quantidade` bens idênticos.
    Devolve a lista de vínculos criados, na ordem dos números.
    """
    from simple_history.utils import bulk_create_with_history

    if forma in (Forma.TRANSFERENCIA, Forma.REINCORPORACAO):
        raise ValidationError("Lote de transferência/reincorporação não é suportado por esta função.")
    _exigir_expediente(expediente)
    if (itens is None) == (quantidade is None):
        raise ValidationError("Informe `itens` ou `quantidade`, não ambos.")
    itens = [{}] * quantidade if itens is None else list(itens)
    if not itens:
        raise ValidationError("Lote vazio.")
    desconhecidos = (set().union(*itens) | set(comuns)) - CAMPOS_ITEM
    if desconhecidos:
        raise ValidationError(f"Campos não reconhecidos: {sorted(desconhecidos)}")

    dados = [{**comuns, **item} for item in itens]
    if any(d.get("local") and d["local"].inventario_id != inventario.pk for d in dados):
        raise ValidationError("Local de outro inventário.")
    # valida tudo antes de gravar qualquer coisa
    erros = []
    for i, d in enumerate(dados, 1):
        v = Vinculo(forma_incorporacao=forma, data_incorporacao=data, expediente_incorporacao=expediente,
                    **{k: d.get(k, "") for k in ("descricao", "estado", "responsavel", "observacoes")},
                    valor_inicial=d.get("valor_inicial"))
        try:
            v.clean_fields(exclude=["bem", "numero"])
        except ValidationError as e:
            erros.append(f"item {i}: {e.message_dict}")
    if erros:
        raise ValidationError(erros[:20] + ([f"... e mais {len(erros) - 20}"] if len(erros) > 20 else []))

    _exigir_conta(inventario, conta)
    bens = bulk_create_with_history(
        [Bem(conta=conta, data_incorporacao_original=d.get("data_incorporacao_original"), conjunto=bool(conjunto))
         for d in dados], Bem
    )
    primeiro = inventario.proximo_numero()
    numeros = bulk_create_with_history(
        [Numero(inventario=inventario, numero=primeiro + i, bem=b) for i, b in enumerate(bens)], Numero
    )
    return bulk_create_with_history([
        Vinculo(bem=b, numero=n, forma_incorporacao=forma, data_incorporacao=data,
                expediente_incorporacao=expediente, valor_inicial=d.get("valor_inicial"),
                descricao=d.get("descricao", ""), estado=d.get("estado", ""), localizacao=d.get("localizacao", ""),
                responsavel=d.get("responsavel", ""), observacoes=d.get("observacoes", ""), local=d.get("local"),
                unidade_id=d["local"].unidade_id if d.get("local") else None)
        for b, n, d in zip(bens, numeros, dados)
    ], Vinculo)


@transaction.atomic
def transferir(*, vinculo_origem, inventario_destino, data, expediente, valor_inicial, descricao=None,
               estado=None, localizacao="", responsavel="", observacoes="", numero_vago=None, local=None):
    """Incorporação por transferência no destino. Fecha o vínculo de origem com a mesma data e o mesmo
    expediente. O bem permanece ativo na origem até esta operação (trânsito é responsabilidade da origem)."""
    _exigir_expediente(expediente)
    origem = Vinculo.objects.select_for_update().get(pk=vinculo_origem.pk)
    if origem.data_baixa:
        raise ValidationError("O bem não está ativo no inventário de origem.")
    if origem.numero.inventario_id == inventario_destino.pk:
        raise ValidationError("Origem e destino são o mesmo inventário.")
    if origem.em_transito():
        raise ValidationError(MSG_EM_TRANSITO)
    if origem.numero.inventario.provisorio or inventario_destino.provisorio:
        raise ValidationError("Inventário provisório não admite transferências até a liberação pela CPAT.")
    if origem.numero.inventario.terceiros != inventario_destino.terceiros:
        raise ValidationError("Bem de terceiros não se transfere para o patrimônio (nem o contrário): "
                              "baixe de um lado e incorpore do outro, com o valor de mercado (Manual de Patrimônio e Inventário, versão 2022, item 6.7).")
    origem.data_baixa = data
    origem.expediente_baixa = expediente
    origem.motivo_baixa = Motivo.TRANSFERENCIA
    _salvar(origem)
    numero = _atribuir_numero(inventario_destino, origem.bem, numero_vago)
    return _salvar(Vinculo(
        bem=origem.bem, numero=numero, forma_incorporacao=Forma.TRANSFERENCIA, data_incorporacao=data,
        expediente_incorporacao=expediente, vinculo_origem=origem, valor_inicial=valor_inicial,
        descricao=origem.descricao if descricao is None else descricao,
        estado=origem.estado if estado is None else estado,
        localizacao=localizacao, responsavel=responsavel, observacoes=observacoes, local=local,
    ))


@transaction.atomic
def reincorporar(*, vinculo_baixado, data, expediente, observacoes=""):
    """Bem baixado que segue em uso: novo vínculo no mesmo número, mesmo bem."""
    _exigir_expediente(expediente)
    origem = Vinculo.objects.select_for_update().get(pk=vinculo_baixado.pk)
    if not origem.data_baixa:
        raise ValidationError("O vínculo não está baixado.")
    if origem.bem.vinculos.filter(data_baixa__isnull=True).exists():
        raise ValidationError("O bem já tem vínculo ativo.")
    if Vinculo.objects.filter(vinculo_origem=origem).exists():
        raise ValidationError("Este vínculo já tem continuação (transferência ou reincorporação).")
    if origem.motivo_baixa == Motivo.TRANSFERENCIA:
        raise ValidationError("Bem baixado por transferência não é reincorporado na origem.")
    return _salvar(Vinculo(
        bem=origem.bem, numero=origem.numero, forma_incorporacao=Forma.REINCORPORACAO, data_incorporacao=data,
        expediente_incorporacao=expediente, vinculo_origem=origem, valor_inicial=origem.valor_inicial,
        descricao=origem.descricao, estado=origem.estado, localizacao=origem.localizacao, local=origem.local,
        responsavel=origem.responsavel, observacoes=observacoes,
    ))


MSG_EM_TRANSITO = Vinculo.MSG_EM_TRANSITO


def _em_transito(vinculo):
    return Transito.objects.filter(vinculo=vinculo, situacao=Transito.Situacao.EM_TRANSITO).exists()


@transaction.atomic
def baixar(*, vinculo, data, expediente, motivo=Motivo.NAO_CLASSIFICADO, observacoes=None):
    _exigir_expediente(expediente)
    if motivo == Motivo.TRANSFERENCIA:
        raise ValidationError("Baixa por transferência é feita pela incorporação no destino (transferir()).")
    v = Vinculo.objects.select_for_update().get(pk=vinculo.pk)
    if v.data_baixa:
        raise ValidationError("O vínculo já está baixado.")
    if _em_transito(v):
        raise ValidationError(MSG_EM_TRANSITO)
    v.data_baixa, v.expediente_baixa, v.motivo_baixa = data, expediente, motivo
    if observacoes is not None:
        v.observacoes = observacoes
    return _salvar(v)


@transaction.atomic
def baixar_lote(*, vinculos, data, expediente, motivo=Motivo.NAO_CLASSIFICADO, observacoes=None):
    """Baixa em lote (ex.: 1.000 computadores antigos doados) numa única transação.

    `vinculos`: queryset ou lista de vínculos. Ou todos são baixados, ou nenhum: se algum não estiver
    ativo ou tiver incorporação posterior à data da baixa, nada é gravado e os problemas são listados.
    `observacoes`, se informado, é acrescentado às observações existentes de cada vínculo.
    """
    from simple_history.utils import bulk_update_with_history

    _exigir_expediente(expediente)
    if motivo == Motivo.TRANSFERENCIA:
        raise ValidationError("Baixa por transferência é feita pela incorporação no destino.")
    if motivo not in Motivo.values:
        raise ValidationError(f"Motivo inválido: {motivo}")
    ids = [v.pk for v in vinculos]
    if not ids:
        raise ValidationError("Lote vazio.")
    lote = list(Vinculo.objects.select_for_update().select_related("numero").filter(pk__in=ids))
    if len(lote) != len(set(ids)):
        raise ValidationError("Algum vínculo do lote não existe.")
    erros = [f"nº {v.numero.numero}: já baixado em {v.data_baixa:%d/%m/%Y}" for v in lote if v.data_baixa]
    erros += [f"nº {v.numero.numero}: incorporado em {v.data_incorporacao:%d/%m/%Y}, depois da baixa"
              for v in lote if v.data_incorporacao > data]
    em_transito = set(Transito.objects.filter(vinculo__in=lote, situacao=Transito.Situacao.EM_TRANSITO)
                      .values_list("vinculo_id", flat=True))
    erros += [f"nº {v.numero.numero}: em trânsito para outro posto" for v in lote if v.pk in em_transito]
    if erros:
        raise ValidationError(erros[:20] + ([f"... e mais {len(erros) - 20}"] if len(erros) > 20 else []))
    for v in lote:
        v.data_baixa, v.expediente_baixa, v.motivo_baixa = data, expediente, motivo
        if observacoes:
            v.observacoes = f"{v.observacoes}\n{observacoes}".strip()
    bulk_update_with_history(lote, Vinculo, ["data_baixa", "expediente_baixa", "motivo_baixa", "observacoes"])
    return lote


@transaction.atomic
def registrar_vago(*, inventario, observacao, numero=None):
    """Registra número vago. Sem número indicado, usa o próximo livre."""
    return _salvar(Numero(inventario=inventario, numero=numero or inventario.proximo_numero(), observacao=observacao))


# ---------------------------------------------------------------- baixa parcial

def _num_pecas_cabecalho(descricao):
    """'FAQUEIRO, COM 605 PEÇAS, ...' → 605."""
    import re
    from .busca import sem_acento
    m = re.search(r"\bcom\s+(\d+)\s+pecas\b", sem_acento(descricao or ""))
    return int(m.group(1)) if m else None


def _soma_pecas_listadas(descricao):
    """Soma das quantidades discriminadas na descrição ('97 GARFOS PARA CARNE, 61 GARFOS...'), sem contar
    o cabeçalho 'COM N PEÇAS'. Devolve None se não houver lista."""
    import re
    from .busca import sem_acento
    texto = re.sub(r"\bcom\s+\d+\s+pecas\b", "", sem_acento(descricao or ""))
    qtds = [int(n) for n in re.findall(r"(?:^|[\s,:;(])(\d+)\s+(?=[a-z])", texto)]
    return sum(qtds) if len(qtds) >= 2 else None


def sugestao_baixa_parcial(descricao):
    """Total de peças sugerido: o do cabeçalho ("COM N PEÇAS"). A soma das quantidades listadas serve só para
    conferência: sozinha, confunde características do bem com peças ("3 prateleiras", "30 kg/cada")."""
    cab = _num_pecas_cabecalho(descricao)
    return {"total": cab, "cabecalho": cab, "soma": _soma_pecas_listadas(descricao) if cab else None}


def classificar_conjuntos(bens, conjunto, usuario=None):
    """Registra a avaliação de bens ainda não avaliados (conjunto = None). Devolve quantos foram gravados."""
    n = 0
    for b in bens:
        if b.conjunto is not None:
            continue
        b.conjunto = bool(conjunto)
        b._change_reason = "Avaliado como conjunto de peças" if conjunto else "Avaliado como bem que não é conjunto"
        if usuario is not None:
            b._history_user = usuario
        b.save()
        n += 1
    return n


def descricao_apos_baixa(descricao, quantidade):
    """Atualiza o 'COM N PEÇAS' do cabeçalho; as quantidades de cada peça são corrigidas por quem registra."""
    import re
    cab = _num_pecas_cabecalho(descricao)
    if not cab or quantidade >= cab:
        return descricao
    return re.sub(r"(\b[Cc][Oo][Mm]\s+)" + str(cab) + r"(\s+[Pp][Ee][ÇçCc][Aa][Ss]\b)",
                  lambda m: f"{m.group(1)}{cab - quantidade}{m.group(2)}", descricao, count=1)


def valor_pro_rata(valor, quantidade, total):
    """Todas as peças valem o mesmo (manual): valor ÷ total × quantidade, arredondado ao centavo."""
    from decimal import ROUND_HALF_UP, Decimal
    if valor is None:
        return None
    return (Decimal(valor) * quantidade / total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@transaction.atomic
def baixa_parcial(*, vinculo, data, expediente, pecas, quantidade, total_pecas, descricao_nova, observacoes="",
                  usuario=None):
    from .models import BaixaParcial
    if not (expediente or "").strip():
        raise ValidationError("A baixa parcial exige o expediente em que o posto informou a CPAT.")
    v = Vinculo.objects.select_for_update().select_related("numero").get(pk=vinculo.pk)
    if v.em_transito():
        raise ValidationError(MSG_EM_TRANSITO)
    if v.data_baixa:
        raise ValidationError("O bem já está baixado.")
    if not v.bem.conjunto:
        raise ValidationError("O bem não está marcado como conjunto de peças.")
    if data < v.data_incorporacao:
        raise ValidationError(f"A data é anterior à incorporação ({v.data_incorporacao:%d/%m/%Y}).")
    if not total_pecas or total_pecas < 2:
        raise ValidationError("Informe o total de peças do conjunto antes da baixa.")
    if not 0 < quantidade < total_pecas:
        raise ValidationError("A quantidade baixada deve ser menor que o total de peças. "
                              "Para baixar o conjunto inteiro, use a baixa do bem.")
    descricao_nova = (descricao_nova or "").strip()
    if not descricao_nova:
        raise ValidationError("Informe a nova descrição do bem.")
    if descricao_nova == v.descricao.strip():
        raise ValidationError("A descrição não foi alterada: ajuste as quantidades das peças baixadas.")
    baixado = valor_pro_rata(v.valor_inicial, quantidade, total_pecas)
    bp = BaixaParcial(vinculo=v, data=data, expediente=expediente.strip(), pecas=pecas.strip(), quantidade=quantidade,
                      total_pecas=total_pecas, valor_antes=v.valor_inicial, valor_baixado=baixado,
                      valor_depois=None if baixado is None else v.valor_inicial - baixado,
                      descricao_antes=v.descricao, descricao_depois=descricao_nova,
                      observacoes=(observacoes or "").strip(), registrado_por=usuario)
    v.descricao, v.valor_inicial = descricao_nova, bp.valor_depois
    v._change_reason = f"Baixa parcial: {quantidade} de {total_pecas} peças (expediente {bp.expediente})"
    _salvar(v)
    bp.full_clean()
    bp.save()
    return bp


# ---------------------------------------------------------------- correções da CPAT

@transaction.atomic
def eliminar_registro(*, vinculo, motivo, data):
    """Registro feito por equívoco (Manual de Patrimônio e Inventário, versão 2022, item 2.9): some do inventário. Se o número não for o último do
    inventário, fica como número vago; se for, é liberado. Só para bens sem trajetória (um único vínculo)."""
    from .models import BaixaParcial, Leitura
    if not (motivo or "").strip():
        raise ValidationError("Informe o motivo.")
    v = Vinculo.objects.select_for_update().select_related("numero__inventario", "bem").get(pk=vinculo.pk)
    if v.em_transito():
        raise ValidationError(MSG_EM_TRANSITO)
    numero, bem = v.numero, v.bem
    if Vinculo.objects.filter(bem=bem).exclude(pk=v.pk).exists() or numero.vinculos.exclude(pk=v.pk).exists():
        raise ValidationError("O bem tem outros vínculos (transferência ou reincorporação): corrija caso a caso.")
    if BaixaParcial.objects.filter(vinculo=v).exists():
        raise ValidationError("O bem tem baixa parcial registrada: corrija caso a caso.")
    ultimo = not numero.inventario.numeros.filter(numero__gt=numero.numero).exists()
    # leituras de verificações passam a apontar para um número vago ou inexistente
    Leitura.objects.filter(vinculo=v).update(
        vinculo=None, resultado=Leitura.Resultado.INEXISTENTE if ultimo else Leitura.Resultado.VAGO)
    v.delete()
    if ultimo:
        numero.delete()
        situacao = "liberado"
    else:
        numero.bem = None
        numero.observacao = f"Registro eliminado por equívoco em {data:%d/%m/%Y}: {motivo.strip()}"
        numero._change_reason = "Registro eliminado pela CPAT"
        numero.save()
        situacao = "vago"
    bem.delete()
    return situacao


# ---------------------------------------------------------------- transferência entre postos (Manual de Patrimônio e Inventário, versão 2022, item 10.7)

def _sem_anotacao(texto, anotacao):
    linhas = [l for l in (texto or "").splitlines() if l.strip() != anotacao.strip()]
    return "\n".join(linhas).strip()


def _anotacao_transito(t):
    return (f"Item em trânsito para {t.posto_destino} desde {t.data_envio:%d/%m/%Y}, "
            f"conforme expediente {t.expediente}")


@transaction.atomic
def enviar_para_posto(*, vinculo, posto_destino, data, expediente, usuario=None):
    """Origem informa o envio a outro posto. O bem continua ativo, com a anotação de trânsito."""
    from .models import Transito
    _exigir_expediente(expediente)
    v = Vinculo.objects.select_for_update().select_related("numero__inventario__posto").get(pk=vinculo.pk)
    if v.data_baixa:
        raise ValidationError("O bem não está ativo.")
    if v.numero.inventario.terceiros:
        raise ValidationError("Bem de terceiros não é transferido entre postos.")
    if posto_destino.pk == v.numero.inventario.posto_id:
        raise ValidationError("Para outro inventário do mesmo posto, use a transferência direta (Manual de Patrimônio e Inventário, versão 2022, item 10.8).")
    if v.transitos.filter(situacao=Transito.Situacao.EM_TRANSITO).exists():
        raise ValidationError("O bem já está em trânsito.")
    t = Transito.objects.create(vinculo=v, posto_destino=posto_destino, data_envio=data, expediente=expediente,
                                observacoes_antes=v.observacoes, enviado_por=usuario)
    v.observacoes = "\n".join(filter(None, [v.observacoes.strip(), _anotacao_transito(t)]))
    v._change_reason = f"Em trânsito para {posto_destino}"
    v._alteracao_do_transito = True
    v.save()
    return t


@transaction.atomic
def cancelar_transito(*, transito, usuario=None, motivo=""):
    from django.utils import timezone
    from .models import Transito
    t = Transito.objects.select_for_update().get(pk=transito.pk)
    if t.situacao != Transito.Situacao.EM_TRANSITO:
        raise ValidationError("O trânsito já foi concluído ou cancelado.")
    v = t.vinculo
    v.observacoes = _sem_anotacao(v.observacoes, _anotacao_transito(t))
    v._change_reason = f"Trânsito para {t.posto_destino} cancelado"
    v._alteracao_do_transito = True
    v.save()
    t.situacao, t.concluido_em, t.concluido_por = Transito.Situacao.CANCELADO, timezone.now(), usuario
    t.motivo_cancelamento = (motivo or "").strip()
    t.save()
    return t


@transaction.atomic
def receber(*, vinculo_origem, inventario_destino, data, expediente, valor_inicial, usuario=None, **campos):
    if inventario_destino.provisorio:
        raise ValidationError("Inventário provisório não recebe bens até a liberação pela CPAT.")
    """Incorpora no destino e baixa na origem (transferir), com as anotações do manual (10.7.3.3, 10.7.4.4,
    10.8.1.5, 10.8.2.3). Conclui o trânsito aberto para o posto de destino, se houver. Sem trânsito aberto, o
    destino "puxa" o bem diretamente."""
    from django.utils import timezone
    from .models import Transito
    if valor_inicial is None:
        raise ValidationError(f"Informe o valor inicial em {inventario_destino.moeda}.")
    origem = Vinculo.objects.select_related("numero__inventario__posto").get(pk=vinculo_origem.pk)
    oi = origem.numero.inventario
    t = origem.transitos.filter(situacao=Transito.Situacao.EM_TRANSITO).first()
    if t and t.posto_destino_id != inventario_destino.posto_id:
        raise ValidationError(f"O bem está em trânsito para {t.posto_destino}. Cancele o trânsito antes.")
    mesmo_posto = oi.posto_id == inventario_destino.posto_id
    de = oi.nome if mesmo_posto else str(oi.posto)
    para = inventario_destino.nome if mesmo_posto else str(inventario_destino.posto)
    obs_destino = (f"Bem transferido {'da' if mesmo_posto else 'de'} {de}, onde estava incorporado com o número de "
                   f"patrimônio {origem.numero.numero}, conforme expediente {expediente}.")
    campos["observacoes"] = "\n".join(filter(None, [obs_destino, (campos.get("observacoes") or "").strip()]))
    if t:  # a chegada encerra o trânsito antes da baixa na origem
        t.situacao, t.concluido_em, t.concluido_por = Transito.Situacao.RECEBIDO, timezone.now(), usuario
        t.save()
    novo = transferir(vinculo_origem=origem, inventario_destino=inventario_destino, data=data,
                      expediente=expediente, valor_inicial=valor_inicial, **campos)
    origem.refresh_from_db()
    texto = origem.observacoes
    if t:
        texto = _sem_anotacao(texto, _anotacao_transito(t))
    origem.observacoes = "\n".join(filter(None, [texto, f"Bem transferido para {para}, conforme expediente "
                                                        f"{expediente}."]))
    origem._change_reason = "Transferência concluída"
    origem.save()
    if t:
        t.vinculo_destino = novo
        t.save()
    return novo


# ---------------------------------------------------------------- inventário provisório (importação)

@transaction.atomic
def liberar_inventario(inventario, usuario=None):
    """Encerra a condição de provisório: o inventário passa a admitir operações e deixa de poder ser apagado."""
    inv = Inventario.objects.select_for_update().get(pk=inventario.pk)
    if not inv.provisorio:
        raise ValidationError("O inventário já está liberado.")
    inv.provisorio = False
    inv._change_reason = "Inventário liberado pela CPAT"
    if usuario is not None:
        inv._history_user = usuario
    inv.save()
    return inv


@transaction.atomic
def apagar_inventario_provisorio(inventario):
    """Apaga um inventário provisório com todos os registros criados pela importação.
    O histórico de alterações registra as exclusões. O posto e as contas criadas permanecem."""
    from .models import Leitura, Local
    inv = Inventario.objects.select_for_update().get(pk=inventario.pk)
    if not inv.provisorio:
        raise ValidationError("Só inventários provisórios podem ser apagados.")
    vinculos = Vinculo.objects.filter(numero__inventario=inv)
    bens = Bem.objects.filter(vinculos__numero__inventario=inv).distinct()
    if Vinculo.objects.filter(bem__in=bens).exclude(numero__inventario=inv).exists():
        raise ValidationError("Há bens deste inventário com registro em outro inventário. Exclusão cancelada.")
    if inv.verificacoes.exists() or Leitura.objects.filter(inventario_etiqueta=inv).exists():
        raise ValidationError("O inventário tem verificações registradas. Exclusão cancelada.")
    ids_bens = list(bens.values_list("pk", flat=True))
    vinculos.delete()  # o histórico registra cada exclusão (sinal post_delete)
    inv.numeros.all().delete()
    Bem.objects.filter(pk__in=ids_bens).delete()
    Local.objects.filter(inventario=inv).delete()
    inv.unidades.all().delete()
    nome = str(inv)
    inv.delete()
    return nome
