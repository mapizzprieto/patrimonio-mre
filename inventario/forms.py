import re

from django import forms

from .locais import ordenados
from django.core.exceptions import ValidationError

from .models import Posto, Conta, Inventario, Local, Numero, Vinculo

FORMAS_NOVAS = [(v, l) for v, l in Vinculo.Forma.choices
                if v in (Vinculo.Forma.COMPRA, Vinculo.Forma.DOACAO, Vinculo.Forma.OUTRA)]
LIMITE_LOTE = 10000
DATA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def faixas_para_numeros(texto):
    """'1-10, 15; 20 22' -> {1..10, 15, 20, 22}"""
    numeros = set()
    for parte in re.split(r"[,;\s]+", texto.strip()):
        if not parte:
            continue
        m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)|(\d+)", parte)
        if not m:
            raise ValidationError(f"Trecho não reconhecido: '{parte}'")
        if m.group(3):
            numeros.add(int(m.group(3)))
        else:
            a, b = int(m.group(1)), int(m.group(2))
            if b < a:
                raise ValidationError(f"Faixa invertida: '{parte}'")
            numeros.update(range(a, b + 1))
        if len(numeros) > LIMITE_LOTE:
            raise ValidationError(f"Mais de {LIMITE_LOTE} números.")
    if not numeros:
        raise ValidationError("Informe ao menos um número.")
    return numeros


class LocalSelect(forms.Select):
    """Select de local com prédio/andar/sala nos atributos, para a escolha em três etapas (local3.js)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.attrs["class"] = "local3"
        self.dados = {}

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        o = super().create_option(name, value, label, selected, index, subindex, attrs)
        d = self.dados.get(str(value))
        if d:
            o["attrs"].update({"data-p": d.predio, "data-a": d.andar, "data-s": d.sala})
        return o


def campo_local(campo, inventario):
    locais = ordenados(inventario)
    campo.widget = LocalSelect()
    campo.widget.dados = {str(l.pk): l for l in locais}
    campo.choices = [("", "—")] + [(l.pk, str(l)) for l in locais]


class _Comuns(forms.Form):
    def __init__(self, *args, inventario=None, **kw):
        super().__init__(*args, **kw)
        self.inventario = inventario
        self.fields["local"].queryset = inventario.locais.all() if inventario else Local.objects.none()
        if inventario:
            campo_local(self.fields["local"], inventario)

    data = forms.DateField(label="Data de incorporação", widget=DATA)
    expediente = forms.CharField(label="Expediente de incorporação", max_length=255)
    valor_inicial = forms.DecimalField(label="Valor inicial", max_digits=18, decimal_places=4, required=False)
    estado = forms.ChoiceField(choices=[("", "—")] + Vinculo.Estado.choices, required=False)
    local = forms.ModelChoiceField(Local.objects.none(), required=False, label="Local",
                                   help_text="Prédio · andar · sala. Locais novos podem ser criados na verificação física.")
    responsavel = forms.CharField(label="Responsável", max_length=255, required=False)
    observacoes = forms.CharField(label="Observações", widget=forms.Textarea(attrs={"rows": 2}), required=False)


class IncorporarForm(_Comuns):
    conta = forms.ModelChoiceField(Conta.objects.all(), required=False,
                                   help_text="Obrigatória, exceto em bens de terceiros.")
    forma = forms.ChoiceField(label="Forma de incorporação", choices=FORMAS_NOVAS)
    descricao = forms.CharField(label="Descrição", widget=forms.Textarea(attrs={"rows": 3}))
    data_incorporacao_original = forms.DateField(
        label="Primeira incorporação no MRE (se anterior)", required=False, widget=DATA,
        help_text="Só se o bem já esteve em outro inventário fora do sistema.")
    numero_vago = forms.ModelChoiceField(
        Numero.objects.none(), required=False, label="Usar número vago",
        help_text="Vazio = próximo número livre. Se usar um número vago, lembre-se de mencioná-lo no expediente "
        "de incorporação.")
    conjunto = forms.BooleanField(
        label="Conjunto de peças (admite baixa parcial)", required=False,
        help_text="Ex.: faqueiro, aparelho de jantar, jogo de copos. Permite baixar depois parte das peças.")
    field_order = ["conta", "forma", "descricao", "conjunto", "data", "expediente", "valor_inicial", "estado"]

    def __init__(self, *args, inventario, **kw):
        super().__init__(*args, inventario=inventario, **kw)
        self.fields["numero_vago"].queryset = inventario.numeros.filter(bem__isnull=True)
        self.fields["numero_vago"].label_from_instance = lambda n: f"nº {n.numero}"



class LoteForm(_Comuns):
    conta = forms.ModelChoiceField(Conta.objects.all(), required=False,
                                   help_text="Obrigatória, exceto em bens de terceiros.")
    forma = forms.ChoiceField(label="Forma de incorporação", choices=FORMAS_NOVAS)
    descricao = forms.CharField(label="Descrição comum", widget=forms.Textarea(attrs={"rows": 2}), required=False,
                                help_text="Usada para todos os bens quando se informa só a quantidade.")
    quantidade = forms.IntegerField(min_value=1, max_value=LIMITE_LOTE, required=False,
                                    help_text="Bens idênticos. Use isto OU a lista abaixo.")
    descricoes = forms.CharField(
        label="Uma descrição por linha", required=False, widget=forms.Textarea(attrs={"rows": 8}),
        help_text="Cada linha vira um bem (ex.: com nº de série). Linhas vazias são ignoradas.")
    conjunto = forms.BooleanField(
        label="Conjunto de peças (admite baixa parcial)", required=False,
        help_text="Ex.: faqueiro, aparelho de jantar, jogo de copos. Permite baixar depois parte das peças.")
    field_order = ["conta", "forma", "data", "expediente", "valor_inicial", "estado", "quantidade",
                   "descricao", "descricoes", "conjunto"]

    def clean(self):
        c = super().clean()
        linhas = [l.strip() for l in (c.get("descricoes") or "").splitlines() if l.strip()]
        qtd = c.get("quantidade")
        if bool(qtd) == bool(linhas):
            raise ValidationError("Informe a quantidade OU a lista de descrições.")
        if qtd and not c.get("descricao"):
            self.add_error("descricao", "Obrigatória quando se informa a quantidade.")
        if len(linhas) > LIMITE_LOTE:
            raise ValidationError(f"Mais de {LIMITE_LOTE} linhas.")
        c["linhas"] = linhas
        return c


class TransferenciaForm(_Comuns):
    inventario_origem = forms.ModelChoiceField(Inventario.objects.none(), label="Inventário de origem")
    numero_origem = forms.IntegerField(label="Número na origem", min_value=1)
    descricao = forms.CharField(label="Descrição", widget=forms.Textarea(attrs={"rows": 3}), required=False,
                                help_text="Vazio = mantém a descrição da origem.")
    field_order = ["inventario_origem", "numero_origem", "data", "expediente", "valor_inicial", "descricao",
                   "estado"]

    def __init__(self, *args, inventario, **kw):
        super().__init__(*args, inventario=inventario, **kw)
        self.destino = inventario
        self.fields["inventario_origem"].queryset = Inventario.objects.exclude(pk=inventario.pk).exclude(provisorio=True).select_related("posto")
        self.fields["data"].label = "Data de chegada / incorporação"
        self.fields["expediente"].help_text = "O mesmo expediente vale como baixa na origem."
        self.fields["valor_inicial"].help_text = f"Em {inventario.moeda}, já convertido."
        self.fields["estado"].help_text = "Vazio = mantém o estado da origem."
        self.origem = None

    def clean(self):
        c = super().clean()
        inv, num = c.get("inventario_origem"), c.get("numero_origem")
        if inv and num:
            v = (Vinculo.objects.select_related("numero__inventario", "bem__conta")
                 .filter(numero__inventario=inv, numero__numero=num, data_baixa__isnull=True).first())
            if v is None:
                raise ValidationError(f"Não há bem ativo com nº {num} em {inv}.")
            self.origem = v
        return c


class ReincorporarForm(forms.Form):
    data = forms.DateField(label="Data de reincorporação", widget=DATA)
    expediente = forms.CharField(label="Expediente", max_length=255)
    observacoes = forms.CharField(label="Observações", widget=forms.Textarea(attrs={"rows": 2}), required=False)


class BaixaForm(forms.Form):
    data = forms.DateField(label="Data de baixa", widget=DATA)
    expediente = forms.CharField(label="Expediente de baixa", max_length=255)
    observacoes = forms.CharField(label="Acrescentar às observações", widget=forms.Textarea(attrs={"rows": 2}),
                                  required=False)


class BaixaNumerosForm(BaixaForm):
    numeros = forms.CharField(label="Números", widget=forms.Textarea(attrs={"rows": 3}),
                              help_text="Ex.: 1-250, 300, 305-310")
    field_order = ["numeros", "data", "expediente", "observacoes"]

    def __init__(self, *args, inventario, **kw):
        super().__init__(*args, **kw)
        self.inventario = inventario
        self.vinculos = []

    def clean_numeros(self):
        nums = faixas_para_numeros(self.cleaned_data["numeros"])
        ativos = {v.numero.numero: v for v in Vinculo.objects.select_related("numero").filter(
            numero__inventario=self.inventario, numero__numero__in=nums, data_baixa__isnull=True)}
        faltam = sorted(nums - set(ativos))
        if faltam:
            from .importacao.planilha import _faixas
            raise ValidationError(f"Sem bem ativo com estes números: {', '.join(_faixas(faltam)[:50])}")
        self.vinculos = [ativos[n] for n in sorted(ativos)]
        return self.cleaned_data["numeros"]


class VagoForm(forms.Form):
    numero = forms.IntegerField(min_value=1, required=False, help_text="Vazio = próximo número livre.")
    observacao = forms.CharField(label="Como o número ficou vago", widget=forms.Textarea(attrs={"rows": 2}))


class _SimNaoAvaliado(forms.NullBooleanSelect):
    def __init__(self, attrs=None):
        super().__init__(attrs)
        self.choices = [("unknown", "Não avaliado"), ("true", "Sim"), ("false", "Não")]


class VinculoEditForm(forms.ModelForm):
    """Edição/correção de um vínculo. Campos estruturais (bem, número, forma, origem) nunca aparecem."""

    conta = forms.ModelChoiceField(Conta.objects.all(), required=False,
                                   help_text="Só a CPAT altera a conta do bem.")
    conjunto = forms.NullBooleanField(
        label="Conjunto de peças (admite baixa parcial)", required=False,
        widget=_SimNaoAvaliado(),
        help_text="Só a CPAT altera depois da incorporação.")

    class Meta:
        model = Vinculo
        fields = ["descricao", "estado", "valor_inicial", "local", "unidade", "responsabilidade_individual",
                  "localizacao", "responsavel", "unidade_responsavel", "observacoes",
                  "data_incorporacao", "expediente_incorporacao", "data_baixa", "expediente_baixa"]
        widgets = {"descricao": forms.Textarea(attrs={"rows": 3}), "observacoes": forms.Textarea(attrs={"rows": 3}),
                   "data_incorporacao": DATA, "data_baixa": DATA}

    carga_acompanha = forms.BooleanField(
        label="Ao mudar o local, passar a carga para a unidade da nova sala", required=False, initial=True,
        help_text="Não vale para bens de responsabilidade individual. Desmarque para manter a unidade atual.")

    def __init__(self, *args, pode_alterar_conta=False, **kw):
        super().__init__(*args, **kw)
        v = self.instance
        inv = v.numero.inventario
        self.fields["local"].queryset = inv.locais.all()
        campo_local(self.fields["local"], inv)
        self._local_antes, self._unidade_antes = v.local_id, v.unidade_id
        if inv.usa_unidades and pode_alterar_conta:  # carga patrimonial: só a CPAT
            self.fields["unidade"].queryset = inv.unidades.filter(ativa=True).order_by("sigla")
        else:
            del self.fields["unidade"], self.fields["responsabilidade_individual"], self.fields["carga_acompanha"]
        if not inv.usa_unidades:
            del self.fields["unidade_responsavel"]
        if pode_alterar_conta:
            self.fields["conta"].initial = v.bem.conta_id
            self.fields["conta"].required = not v.numero.inventario.terceiros
            self.fields["conjunto"].initial = v.bem.conjunto
        else:
            del self.fields["conta"], self.fields["conjunto"]
        if v.forma_incorporacao == Vinculo.Forma.TRANSFERENCIA:
            del self.fields["data_incorporacao"], self.fields["expediente_incorporacao"]
        if v.data_baixa is None or hasattr(v, "vinculo_seguinte"):
            # baixa só pela operação; baixa ligada a transferência/reincorporação não se edita aqui
            del self.fields["data_baixa"], self.fields["expediente_baixa"]

    def save(self, commit=True):
        from .unidades import carga_sugerida
        v = self.instance
        if ("carga_acompanha" in self.cleaned_data and self.cleaned_data["carga_acompanha"]
                and v.local_id != self._local_antes and v.unidade_id == self._unidade_antes):
            v.unidade_id = carga_sugerida(v, v.local)
        if v.local_id != self._local_antes:
            v.nao_localizado_desde, v.nao_localizado_relatorio = None, None
        v = super().save(commit)
        bem_mudou = False
        if "conta" in self.cleaned_data and self.cleaned_data["conta"] != v.bem.conta:
            v.bem.conta = self.cleaned_data["conta"]
            bem_mudou = True
        if "conjunto" in self.cleaned_data and self.cleaned_data["conjunto"] != v.bem.conjunto:
            v.bem.conjunto = self.cleaned_data["conjunto"]
            bem_mudou = True
        if bem_mudou:
            v.bem.save()
        return v


class BaixaParcialForm(forms.Form):
    data = forms.DateField(label="Data", widget=DATA)
    expediente = forms.CharField(label="Expediente", max_length=255,
                                 help_text="Expediente em que o posto informou a CPAT da baixa parcial.")
    pecas = forms.CharField(label="Peças baixadas", max_length=500,
                            help_text="Ex.: 1 colher para peneirar açúcar; 2 pratos rasos.")
    quantidade = forms.IntegerField(label="Quantidade de peças baixadas", min_value=1)
    total_pecas = forms.IntegerField(label="Total de peças antes da baixa", min_value=2,
                                     help_text="Base do cálculo pro rata: todas as peças valem o mesmo.")
    descricao = forms.CharField(label="Nova descrição", widget=forms.Textarea(attrs={"rows": 9}),
                                help_text="Corrija a quantidade das peças baixadas. O total do cabeçalho "
                                          "(\"COM N PEÇAS\") é atualizado na conferência.")
    observacoes = forms.CharField(label="Observações", widget=forms.Textarea(attrs={"rows": 2}), required=False)


class EliminarRegistroForm(forms.Form):
    motivo = forms.CharField(label="Motivo", widget=forms.Textarea(attrs={"rows": 3}),
                             help_text="Ex.: bem incorporado em duplicidade; registro de bem de consumo.")


class EnviarPostoForm(forms.Form):
    posto_destino = forms.ModelChoiceField(Posto.objects.none(), label="Posto de destino")
    data = forms.DateField(label="Data do envio", widget=DATA)
    expediente = forms.CharField(label="Expediente de referência", max_length=255)

    def __init__(self, *args, origem, **kw):
        super().__init__(*args, **kw)
        self.fields["posto_destino"].queryset = Posto.objects.exclude(pk=origem.pk).order_by("nome")
        self.fields["posto_destino"].help_text = ("O posto de destino escolhe o inventário ao confirmar a chegada. "
                                                  "Até lá, o bem continua ativo aqui.")


class CancelarTransitoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", widget=forms.Textarea(attrs={"rows": 2}), required=False)


class ReceberTransitoForm(forms.Form):
    inventario = forms.ModelChoiceField(Inventario.objects.none(), label="Incorporar no inventário")
    data = forms.DateField(label="Data de chegada", widget=DATA,
                           help_text="Data do despacho que confirma a chegada (Manual de Patrimônio e Inventário, versão 2022, item 10.7.4.2).")
    expediente = forms.CharField(label="Expediente de referência", max_length=255)
    valor_inicial = forms.DecimalField(label="Valor inicial", max_digits=18, decimal_places=4, min_value=0,
                                       help_text="Na moeda do inventário de destino. Não há conversão automática.")
    observacoes = forms.CharField(label="Observações", widget=forms.Textarea(attrs={"rows": 2}), required=False,
                                  help_text="A anotação de origem do bem (Manual de Patrimônio e Inventário, versão 2022, item 10.7.4.4) é incluída automaticamente.")

    def __init__(self, *args, transito, **kw):
        super().__init__(*args, **kw)
        self.fields["inventario"].queryset = transito.posto_destino.inventarios.filter(terceiros=False, provisorio=False)
        self.fields["inventario"].label_from_instance = lambda i: f"{i.nome} ({i.moeda})"
        self.fields["expediente"].initial = transito.expediente


class ImportarPlanilhaForm(forms.Form):
    arquivo = forms.FileField(label="Planilha (.xlsx, modelo CPAT)",
                              widget=forms.ClearableFileInput(attrs={"accept": ".xlsx"}))
    posto = forms.ModelChoiceField(Posto.objects.order_by("nome"), required=False, label="Posto",
                                   empty_label="— posto novo —")
    novo_posto = forms.CharField(label="Nome do posto novo", required=False, max_length=120,
                                 help_text='Ex.: "CG Londres", "E Atenas".')
    cidade = forms.CharField(required=False, max_length=120)
    pais = forms.CharField(label="País", required=False, max_length=120)
    continente = forms.ChoiceField(required=False, choices=[("", "—")] + list(Posto.Continente.choices))
    siafizado = forms.ChoiceField(required=False, label="Siafizado",
                                  choices=[("", "Não informado"), ("sim", "Sim"), ("nao", "Não")])
    inventario = forms.CharField(label="Inventário", max_length=120,
                                 help_text='"Chancelaria", "Residência", "Bens de terceiros" ou outro nome.',
                                 widget=forms.TextInput(attrs={"list": "nomes-inventario"}))
    moeda = forms.CharField(required=False, max_length=3,
                            help_text="Código ISO de 3 letras. Em branco: a da célula E6 da planilha.")

    def clean_arquivo(self):
        a = self.cleaned_data["arquivo"]
        if not a.name.lower().endswith(".xlsx"):
            raise ValidationError("Envie um arquivo .xlsx.")
        return a

    def clean_moeda(self):
        m = self.cleaned_data["moeda"].strip().upper()
        if m and (len(m) != 3 or not m.isalpha()):
            raise ValidationError("Use o código ISO de 3 letras (ex.: GBP).")
        return m

    def clean(self):
        c = super().clean()
        novo = (c.get("novo_posto") or "").strip()
        if bool(c.get("posto")) == bool(novo):
            raise ValidationError("Escolha um posto existente ou informe o nome de um posto novo.")
        if novo and Posto.objects.filter(nome__iexact=novo).exists():
            self.add_error("novo_posto", "Já existe posto com esse nome; escolha-o na lista.")
        c["novo_posto"] = novo
        return c
