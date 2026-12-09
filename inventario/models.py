"""Modelo de dados do registro de inventário.

Estrutura:
  Posto 1-N Inventario 1-N Numero
  Bem 1-N Vinculo  (um vínculo = passagem do bem por um inventário, sob um número)
  Numero N-1 Bem   (número vago = Numero sem bem)

Regras garantidas pelo banco:
  - nome de inventário único dentro do posto;
  - número único dentro do inventário (bens e vagos juntos);
  - no máximo um vínculo ativo (sem data de baixa) por bem;
  - cada vínculo é origem de no máximo um outro (transferência ou reincorporação).

Regras verificadas em clean() / nos serviços (services.py):
  - o vínculo usa um número que pertence ao mesmo bem;
  - número usado por um bem nunca é reatribuído;
  - incorporação e baixa sempre com expediente (comunicação do posto à CPAT, qualquer que seja a plataforma);
  - baixa não anterior à incorporação; motivo de baixa obrigatório quando há baixa;
  - transferência e reincorporação exigem vínculo de origem coerente.

Contabilidade (depreciação, valor atual, relatórios por conta) está fora deste MVP.
"""
from datetime import date

from django.core.exceptions import ValidationError
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Max, Q
from simple_history.models import HistoricalRecords

CHANCELARIA = "Chancelaria"
TERCEIROS = "Bens de terceiros"
RESIDENCIA = "Residência"


class Posto(models.Model):
    nome = models.CharField(max_length=120, unique=True)
    siafizado = models.BooleanField(
        null=True,
        blank=True,
        help_text="Vazio = não informado. Postos não siafizados têm inventário em USD e contabilidade pelo EFNY.",
    )
    exige_chancelaria = models.BooleanField(
        "exige inventário Chancelaria", default=True,
        help_text="Desmarcar só para a SERE, onde não se fala em chancelaria.")
    cidade = models.CharField(max_length=120, blank=True)
    pais = models.CharField("país", max_length=120, blank=True)
    class Continente(models.TextChoices):
        AFRICA = "África", "África"
        AMERICA_NORTE = "América do Norte", "América do Norte"
        AMERICA_CENTRAL = "América Central e Caribe", "América Central e Caribe"
        AMERICA_SUL = "América do Sul", "América do Sul"
        ASIA = "Ásia", "Ásia"
        EUROPA = "Europa", "Europa"
        ORIENTE_MEDIO = "Oriente Médio", "Oriente Médio"
        OCEANIA = "Oceania", "Oceania"

    continente = models.CharField(max_length=60, blank=True, choices=Continente.choices)
    history = HistoricalRecords()

    class Meta:
        ordering = ["nome"]

    def __str__(self):
        return self.nome

    @property
    def tem_chancelaria(self):
        return self.inventarios.filter(nome=CHANCELARIA).exists()

    @property
    def falta_chancelaria(self):
        return self.exige_chancelaria and not self.tem_chancelaria


class FuncaoPosto(models.Model):
    """Quem ocupou cada função no posto, com período."""

    class Funcao(models.TextChoices):
        CHEFE = "chefe", "Chefe do posto"
        GESTOR_PATRIMONIAL = "gestor_patrimonial", "Gestor patrimonial"
        CHEFE_ADMINISTRACAO = "chefe_administracao", "Chefe da administração"
        OUTRA = "outra", "Outra"

    posto = models.ForeignKey(Posto, on_delete=models.CASCADE, related_name="funcoes")
    funcao = models.CharField("função", max_length=30, choices=Funcao.choices)
    nome = models.CharField(max_length=200)
    inicio = models.DateField("início")
    fim = models.DateField(null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        ordering = ["posto__nome", "funcao", "-inicio"]
        verbose_name = "função no posto"
        verbose_name_plural = "funções no posto"

    def __str__(self):
        return f"{self.get_funcao_display()} – {self.nome}"

    def clean(self):
        if self.fim and self.inicio and self.fim < self.inicio:
            raise ValidationError({"fim": "O fim não pode ser anterior ao início."})


class Inventario(models.Model):
    """Conjunto de bens de um espaço físico sob gestão do posto. O nome é só um rótulo."""

    posto = models.ForeignKey(Posto, on_delete=models.PROTECT, related_name="inventarios")
    nome = models.CharField(max_length=120, help_text='"Chancelaria" (obrigatório no posto), "Residência" ou outro nome único no posto.')
    moeda = models.CharField(max_length=3, help_text="Código ISO 4217, ex.: GBP, USD, EUR.")
    residencia = models.BooleanField(
        "inventário de residência", default=False,
        help_text="Relatórios de verificação de residência são assinados só pelo chefe do posto.")
    usa_unidades = models.BooleanField(
        "usa unidades responsáveis", default=False,
        help_text="Carga patrimonial por unidade e inventário físico anual por unidade (SERE).")
    terceiros = models.BooleanField(
        "bens de terceiros", default=False, editable=False,
        help_text="Bens que estão no posto mas não pertencem à União. Não entram na contabilidade nem no SIAFI. "
                  'Marcado automaticamente quando o inventário se chama "Bens de terceiros".')
    provisorio = models.BooleanField(
        "provisório", default=False, editable=False,
        help_text="Importado pela CPAT e ainda não liberado. Não admite operações; pode ser apagado pela CPAT.")
    history = HistoricalRecords()

    class Meta:
        ordering = ["posto__nome", "nome"]
        verbose_name = "inventário"
        constraints = [
            models.UniqueConstraint(fields=["posto", "nome"], name="nome_inventario_unico_no_posto"),
        ]

    def __str__(self):
        return f"{self.posto} – {self.nome}"

    def clean(self):
        if self.moeda:
            self.moeda = self.moeda.strip().upper()
            if len(self.moeda) != 3 or not self.moeda.isalpha():
                raise ValidationError({"moeda": "Use o código ISO de 3 letras (ex.: GBP)."})

    @staticmethod
    def nome_padrao(nome):
        """Qualquer grafia de "bens de terceiros" vira "Bens de terceiros"."""
        from .busca import sem_acento
        chave = " ".join(sem_acento(nome or "").replace("/", " ").split())
        return TERCEIROS if chave in ("bens de terceiros", "terceiros", "bens terceiros") else nome

    def save(self, *args, **kwargs):
        self.nome = self.nome_padrao(self.nome)
        self.terceiros = self.nome == TERCEIROS
        super().save(*args, **kwargs)

    def proximo_numero(self):
        maior = self.numeros.aggregate(m=Max("numero"))["m"] or 0
        return maior + 1


class Local(models.Model):
    """Espaço físico dentro de um inventário: prédio, andar e sala (ex.: Anexo I · 6º andar · Sala 629)."""

    inventario = models.ForeignKey(Inventario, on_delete=models.PROTECT, related_name="locais")
    predio = models.CharField("prédio", max_length=120, blank=True)
    andar = models.CharField(max_length=60, blank=True)
    sala = models.CharField(max_length=120)
    unidade = models.ForeignKey("Unidade", on_delete=models.PROTECT, null=True, blank=True, related_name="locais",
                                help_text="Unidade responsável pela sala (só em inventários que usam unidades).")
    history = HistoricalRecords()

    class Meta:
        ordering = ["inventario", "predio", "andar", "sala"]
        verbose_name_plural = "locais"
        constraints = [
            models.UniqueConstraint(fields=["inventario", "predio", "andar", "sala"], name="local_unico_no_inventario"),
        ]

    def __str__(self):
        return " · ".join(p for p in (self.predio, self.andar, self.sala) if p)


class Conta(models.Model):
    codigo = models.CharField("código SIAFI", max_length=9, unique=True)
    descricao = models.CharField("descrição", max_length=200)
    grupo_antigo = models.PositiveSmallIntegerField(null=True, blank=True, unique=True)
    valor_residual = models.DecimalField(
        "valor residual", max_digits=5, decimal_places=4, default=Decimal("0.1"),
        help_text="Fração do valor inicial que resta ao fim da vida útil (0,1 = 10%). 1 = não deprecia.")
    vida_util_meses = models.PositiveIntegerField("vida útil (meses)", default=120)
    history = HistoricalRecords()

    class Meta:
        ordering = ["codigo"]

    def __str__(self):
        grupo = f" (grupo {self.grupo_antigo})" if self.grupo_antigo is not None else ""
        return f"{self.codigo} – {self.descricao}{grupo}"


class Bem(models.Model):
    """O objeto físico. Quase tudo que se descreve sobre ele fica no vínculo."""

    conta = models.ForeignKey(Conta, on_delete=models.PROTECT, related_name="bens", null=True, blank=True,
                              help_text="Obrigatória, exceto para bens de terceiros (Manual de Patrimônio e Inventário, versão 2022, item 6.2.2).")
    data_incorporacao_original = models.DateField(
        "primeira incorporação (anterior ao sistema)",
        null=True,
        blank=True,
        help_text="Data da primeira incorporação em inventário do MRE, quando ela é anterior aos vínculos registrados "
        "no sistema (coluna I da planilha). Deixe vazio se o primeiro vínculo registrado é a primeira incorporação.",
    )
    conjunto = models.BooleanField(
        "conjunto de peças (admite baixa parcial)", null=True, blank=True,
        help_text="Marcado na incorporação. Vazio = ainda não avaliado (bens vindos das planilhas).")
    history = HistoricalRecords()

    class Meta:
        verbose_name_plural = "bens"

    def __str__(self):
        v = self.vinculo_atual
        return f"Bem {self.pk}" + (f" – {v.numero} – {v.descricao[:60]}" if v else "")

    @property
    def vinculo_atual(self):
        """Vínculo ativo; se não houver, o mais recente."""
        return self.vinculos.select_related("numero__inventario__posto").order_by(
            models.F("data_baixa").desc(nulls_first=True), "-data_incorporacao", "-pk"
        ).first()

    @property
    def primeira_incorporacao(self):
        datas = [d for d in self.vinculos.values_list("data_incorporacao", flat=True) if d]
        if self.data_incorporacao_original:
            datas.append(self.data_incorporacao_original)
        return min(datas) if datas else None


class Numero(models.Model):
    """Número de registro dentro de um inventário. Sem bem = número vago."""

    inventario = models.ForeignKey(Inventario, on_delete=models.PROTECT, related_name="numeros")
    numero = models.PositiveIntegerField("número")
    bem = models.ForeignKey(Bem, on_delete=models.PROTECT, null=True, blank=True, related_name="numeros")
    observacao = models.TextField("observação", blank=True, help_text="Para vagos: como o número ficou vago.")
    history = HistoricalRecords()

    class Meta:
        ordering = ["inventario__posto__nome", "inventario__nome", "numero"]
        verbose_name = "número"
        constraints = [
            models.UniqueConstraint(fields=["inventario", "numero"], name="numero_unico_no_inventario"),
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._bem_original_id = self.bem_id

    def __str__(self):
        return f"{self.inventario} nº {self.numero}" + (" (vago)" if self.vago else "")

    @property
    def vago(self):
        return self.bem_id is None

    def clean(self):
        if self.pk and self._bem_original_id is not None and self.bem_id != self._bem_original_id:
            raise ValidationError({"bem": "Número já usado por um bem não pode ser reatribuído nem liberado."})


class Vinculo(models.Model):
    """Passagem de um bem por um inventário: da incorporação à baixa."""

    class Forma(models.TextChoices):
        COMPRA = "compra", "Compra"
        DOACAO = "doacao", "Doação"
        TRANSFERENCIA = "transferencia", "Transferência"
        REINCORPORACAO = "reincorporacao", "Reincorporação"
        OUTRA = "outra", "Outra"
        NAO_INFORMADA = "nao_informada", "Não informada (dado anterior ao sistema)"

    class Motivo(models.TextChoices):
        # Classificação dos motivos de baixa (doação, inutilização, relação-carga...) fica para depois do MVP.
        # Por ora o sistema só distingue a transferência (preenchida automaticamente) do resto.
        TRANSFERENCIA = "transferencia", "Transferência"
        NAO_CLASSIFICADO = "nao_classificado", "Não classificado"

    class Estado(models.TextChoices):
        BOM = "bom", "Bom"
        REGULAR = "regular", "Regular"
        PESSIMO = "pessimo", "Péssimo"
        INSERVIVEL = "inservivel", "Inservível"

    bem = models.ForeignKey(Bem, on_delete=models.PROTECT, related_name="vinculos")
    numero = models.ForeignKey(Numero, on_delete=models.PROTECT, related_name="vinculos", verbose_name="número")

    forma_incorporacao = models.CharField("forma de incorporação", max_length=20, choices=Forma.choices)
    data_incorporacao = models.DateField("data de incorporação")
    expediente_incorporacao = models.CharField(
        "expediente de incorporação", max_length=255,
        help_text="Comunicação do posto à CPAT (hoje minimemo; a plataforma pode mudar). Se usar número vago, "
        "o expediente deve mencioná-lo.")
    vinculo_origem = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vinculo_seguinte",
        verbose_name="vínculo de origem",
        help_text="Para transferência: vínculo no inventário de origem. Para reincorporação: vínculo baixado.",
    )

    valor_inicial = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    descricao = models.TextField("descrição")
    estado = models.CharField(max_length=12, choices=Estado.choices, blank=True)
    local = models.ForeignKey(Local, on_delete=models.PROTECT, null=True, blank=True, related_name="vinculos")
    localizacao = models.CharField("localização (registro anterior)", max_length=255, blank=True,
                                   help_text="Texto livre herdado das planilhas. O local atual fica em 'local'.")
    responsavel = models.CharField("responsável", max_length=255, blank=True)
    unidade_responsavel = models.CharField("unidade responsável (registro anterior)", max_length=255, blank=True,
                                           help_text="Texto herdado das planilhas. A carga atual fica em 'unidade'.")
    unidade = models.ForeignKey("Unidade", on_delete=models.PROTECT, null=True, blank=True, related_name="carga",
                                verbose_name="unidade responsável (carga)")
    responsabilidade_individual = models.BooleanField(
        default=False, help_text="A responsabilidade é do servidor indicado (ex.: tokens); mudar o local não muda a carga.")
    nao_localizado_desde = models.DateField("não localizado desde", null=True, blank=True)
    nao_localizado_relatorio = models.ForeignKey("RelatorioUnidade", on_delete=models.SET_NULL, null=True, blank=True,
                                                 related_name="+")
    ultima_observacao_em = models.DateTimeField("última observação física", null=True, blank=True)
    ultima_observacao_relatorio = models.ForeignKey("RelatorioUnidade", on_delete=models.SET_NULL, null=True,
                                                    blank=True, related_name="+")
    codigo_siads = models.CharField("código SIADS", max_length=30, blank=True)
    descricao_siads = models.CharField("descrição SIADS", max_length=255, blank=True)
    observacoes = models.TextField("observações", blank=True)

    data_baixa = models.DateField("data de baixa", null=True, blank=True)
    expediente_baixa = models.CharField("expediente de baixa", max_length=255, blank=True,
                                        help_text="Obrigatório quando há data de baixa.")
    motivo_baixa = models.CharField("motivo da baixa", max_length=20, choices=Motivo.choices, blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["numero__inventario__posto__nome", "numero__inventario__nome", "numero__numero", "data_incorporacao"]
        verbose_name = "vínculo"
        constraints = [
            models.UniqueConstraint(
                fields=["bem"], condition=Q(data_baixa__isnull=True), name="um_vinculo_ativo_por_bem"
            ),
        ]

    def __str__(self):
        return f"{self.numero} – {self.descricao[:60]}"

    @property
    def inventario(self):
        return self.numero.inventario

    @property
    def onde(self):
        """Local estruturado, se houver; senão o texto herdado."""
        return str(self.local) if self.local_id else self.localizacao

    def situacao(self, em=None):
        em = em or date.today()
        if self.data_incorporacao > em:
            return "Não incorporado"
        if self.data_baixa and self.data_baixa <= em:
            return "Baixado"
        return "Ativo"

    MSG_EM_TRANSITO = ("O bem está em trânsito para outro posto e não pode ser alterado. Conclua a transferência "
                       "(no destino) ou cancele o trânsito (na origem).")

    def em_transito(self):
        return self.pk is not None and self.transitos.filter(situacao="em_transito").exists()

    def save(self, *args, **kwargs):
        # bem em trânsito não se altera; só as rotinas do próprio trânsito (envio, cancelamento) marcam a exceção
        if not getattr(self, "_alteracao_do_transito", False) and self.em_transito():
            raise ValidationError(self.MSG_EM_TRANSITO)
        super().save(*args, **kwargs)

    def clean(self):
        erros = {}
        if self.local_id and self.numero_id and self.local.inventario_id != self.numero.inventario_id:
            erros["local"] = "Este local pertence a outro inventário."
        if self.numero_id and self.bem_id and self.numero.bem_id != self.bem_id:
            erros["numero"] = "Este número pertence a outro bem (ou é vago)."
        if self.data_baixa and self.data_incorporacao and self.data_baixa < self.data_incorporacao:
            erros["data_baixa"] = "A baixa não pode ser anterior à incorporação."
        if self.data_baixa and not (self.expediente_baixa or "").strip():
            erros["expediente_baixa"] = "Toda baixa exige expediente."
        if self.data_baixa and not self.motivo_baixa:
            self.motivo_baixa = self.Motivo.NAO_CLASSIFICADO
        if not self.data_baixa and self.motivo_baixa:
            erros["motivo_baixa"] = "Motivo de baixa sem data de baixa."
        origem = self.vinculo_origem
        if self.forma_incorporacao in (self.Forma.TRANSFERENCIA, self.Forma.REINCORPORACAO) and not origem:
            erros["vinculo_origem"] = "Transferência e reincorporação exigem o vínculo de origem."
        if origem:
            if origem.bem_id != self.bem_id:
                erros["vinculo_origem"] = "O vínculo de origem é de outro bem."
            elif self.forma_incorporacao == self.Forma.TRANSFERENCIA:
                if self.numero_id and origem.numero.inventario_id == self.numero.inventario_id:
                    erros["vinculo_origem"] = "Transferência para o mesmo inventário."
                elif origem.motivo_baixa != self.Motivo.TRANSFERENCIA or origem.data_baixa != self.data_incorporacao:
                    erros["vinculo_origem"] = "A origem deve estar baixada por transferência na mesma data."
            elif self.forma_incorporacao == self.Forma.REINCORPORACAO:
                if origem.numero_id != self.numero_id:
                    erros["vinculo_origem"] = "A reincorporação usa o mesmo número do vínculo baixado."
                elif not origem.data_baixa:
                    erros["vinculo_origem"] = "O vínculo de origem não está baixado."
            else:
                erros["vinculo_origem"] = "Vínculo de origem só se aplica a transferência ou reincorporação."
        if erros:
            raise ValidationError(erros)


class PerfilUsuario(models.Model):
    """Quem vê o quê. CPAT vê todos os postos; operador vê os postos indicados (normalmente um)."""

    class Tipo(models.TextChoices):
        CPAT = "cpat", "CPAT (todos os postos)"
        OPERADOR = "operador", "Operador (postos indicados)"
        INVENTARIANTE = "inventariante", "Inventariante de unidade da SERE"
        EFNY = "efny", "EFNY – contabilidade dos não siafizados"

    usuario = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name="perfil")
    tipo = models.CharField(max_length=13, choices=Tipo.choices, default=Tipo.OPERADOR)
    postos = models.ManyToManyField(Posto, blank=True, related_name="operadores",
                                    help_text="Só para operadores. Normalmente um posto; outros em caso de apoio.")
    unidades = models.ManyToManyField("Unidade", blank=True, related_name="inventariantes",
                                      help_text="Unidades cujo inventário físico anual a pessoa pode fazer.")
    efny = models.BooleanField(
        "acesso EFNY", default=False,
        help_text="Vê a contabilidade dos postos não siafizados (EFNY), além do que o perfil já permite.")
    history = HistoricalRecords()

    class Meta:
        verbose_name = "perfil de usuário"
        verbose_name_plural = "perfis de usuário"

    def __str__(self):
        return f"{self.usuario} – {self.get_tipo_display()}"


# ================================================================ verificação física

class Verificacao(models.Model):
    """Procedimento de verificação física de um inventário inteiro. Fica em andamento enquanto as
    listas são resolvidas; é encerrada para gerar o relatório a ser assinado."""

    class Situacao(models.TextChoices):
        ANDAMENTO = "andamento", "Em andamento"
        ENCERRADA = "encerrada", "Encerrada"

    class Tipo(models.TextChoices):
        COMPLETO = "completo", "Inventário físico"
        PARCIAL = "parcial", "Verificação parcial"

    inventario = models.ForeignKey(Inventario, on_delete=models.PROTECT, related_name="verificacoes")
    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.COMPLETO,
                            help_text="Inventário físico: inventário inteiro, com listas e relatório assinado. "
                                      "Verificação parcial: alguns bens, com correção imediata de estado, local e responsável.")
    situacao = models.CharField(max_length=10, choices=Situacao.choices, default=Situacao.ANDAMENTO)
    aberta_em = models.DateTimeField(auto_now_add=True)
    aberta_por = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="+")
    encerrada_em = models.DateTimeField(null=True, blank=True)
    encerrada_por = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    observacoes = models.TextField("observações", blank=True)
    relatorio = models.JSONField(null=True, blank=True, help_text="Retrato das listas no encerramento.")
    resultados_aplicados_em = models.DateTimeField(null=True, blank=True)
    history = HistoricalRecords(excluded_fields=["relatorio"])  # o retrato já é guardado uma vez; não repetir no histórico

    class Meta:
        ordering = ["-aberta_em"]
        verbose_name = "verificação física"
        verbose_name_plural = "verificações físicas"
        constraints = [
            models.UniqueConstraint(fields=["inventario"], condition=Q(situacao="andamento", tipo="completo"),
                                    name="um_inventario_fisico_aberto_por_inventario"),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} de {self.inventario} ({self.aberta_em:%d/%m/%Y})"

    @property
    def aberta(self):
        return self.situacao == self.Situacao.ANDAMENTO

    @property
    def parcial(self):
        return self.tipo == self.Tipo.PARCIAL


class Leitura(models.Model):
    """Um número de etiqueta lido (ou digitado) numa sala durante a verificação."""

    class Resultado(models.TextChoices):
        ATIVO = "ativo", "Ativo no inventário"
        BAIXADO = "baixado", "Baixado no inventário"
        VAGO = "vago", "Número vago no inventário"
        INEXISTENTE = "inexistente", "Número inexistente no inventário"

    class Desfecho(models.TextChoices):
        E_O_BEM = "e_o_bem", "Conferido: é o bem registrado"
        NAO_E_O_BEM = "nao_e_o_bem", "Não é o bem registrado"

    verificacao = models.ForeignKey(Verificacao, on_delete=models.CASCADE, related_name="leituras")
    local = models.ForeignKey(Local, on_delete=models.PROTECT, null=True, blank=True, related_name="leituras")
    numero = models.PositiveIntegerField("número lido")
    vinculo = models.ForeignKey(Vinculo, on_delete=models.PROTECT, null=True, blank=True, related_name="leituras")
    resultado = models.CharField(max_length=12, choices=Resultado.choices)
    estado_observado = models.CharField(max_length=12, choices=Vinculo.Estado.choices, blank=True)
    nao_confere = models.BooleanField("não condiz com a descrição", default=False)
    descricao_observada = models.TextField("o que foi encontrado", blank=True)
    observacoes = models.TextField("observações do bem", null=True, blank=True,
                                   help_text="Texto completo do campo Observações após a leitura (vazio = não mexer).")
    desfecho = models.CharField(max_length=12, choices=Desfecho.choices, blank=True)
    outro_inventario = models.BooleanField("etiqueta de outro inventário", default=False)
    inventario_etiqueta = models.ForeignKey(Inventario, on_delete=models.PROTECT, null=True, blank=True,
                                            related_name="+", verbose_name="inventário da etiqueta")
    duplicata_de = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True,
                                     related_name="duplicatas", verbose_name="mesma etiqueta que")
    resolvido = models.BooleanField(default=False)
    resolucao = models.TextField("resolução", blank=True)
    alteracoes = models.JSONField(null=True, blank=True,
                                  help_text="Verificação parcial: o que a leitura alterou no bem ({campo: [antes, depois]}).")
    usuario = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="+")
    momento = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-atualizado_em"]
        constraints = [
            # cada número tem uma única leitura "principal" por verificação; repetições são duplicatas
            models.UniqueConstraint(fields=["verificacao", "numero"], condition=Q(duplicata_de__isnull=True),
                                    name="uma_leitura_principal_por_numero"),
        ]

    def __str__(self):
        return f"nº {self.numero}" + (f" em {self.local}" if self.local_id else "")


class SemEtiqueta(models.Model):
    """Bem encontrado sem etiqueta de patrimônio, descrito por quem fez a verificação."""

    verificacao = models.ForeignKey(Verificacao, on_delete=models.CASCADE, related_name="sem_etiqueta")
    local = models.ForeignKey(Local, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    descricao = models.TextField("descrição")
    estado = models.CharField(max_length=12, choices=Vinculo.Estado.choices, blank=True)
    vinculo_identificado = models.ForeignKey(
        Vinculo, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        verbose_name="identificado como", help_text="Bem não encontrado que corresponde a este item (precisa de nova etiqueta).")
    origem_leitura = models.ForeignKey(Leitura, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                       help_text="Leitura duplicada da qual este item saiu (etiqueta removida).")
    resolvido = models.BooleanField(default=False)
    resolucao = models.TextField("resolução", blank=True)
    usuario = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, related_name="+")
    momento = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["momento"]
        verbose_name = "bem sem etiqueta"
        verbose_name_plural = "bens sem etiqueta"
        constraints = [
            models.UniqueConstraint(fields=["verificacao", "vinculo_identificado"],
                                    condition=Q(vinculo_identificado__isnull=False), name="identificacao_unica"),
        ]

    def __str__(self):
        return f"{self.descricao[:50]} ({self.local})"


class MapeamentoLocalizacao(models.Model):
    """De-para entre um texto de localização herdado das planilhas e um local estruturado."""

    inventario = models.ForeignKey(Inventario, on_delete=models.CASCADE, related_name="mapeamentos")
    texto = models.CharField("localização na planilha", max_length=255)
    local = models.ForeignKey(Local, on_delete=models.SET_NULL, null=True, blank=True, related_name="mapeamentos")
    ignorar = models.BooleanField(default=False, help_text="O texto não descreve um local (ex.: 'BENS BAIXADOS').")
    history = HistoricalRecords()

    class Meta:
        ordering = ["inventario", "texto"]
        verbose_name = "de-para de localização"
        verbose_name_plural = "de-para de localizações"
        constraints = [models.UniqueConstraint(fields=["inventario", "texto"], name="mapeamento_unico")]

    def __str__(self):
        return f"{self.texto} → {'(ignorar)' if self.ignorar else self.local or '—'}"


class SolicitacaoAcesso(models.Model):
    """Pedido de perfil feito pelo próprio usuário; decidido pela CPAT."""

    class Situacao(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        APROVADA = "aprovada", "Aprovada"
        RECUSADA = "recusada", "Recusada"

    usuario = models.ForeignKey("auth.User", on_delete=models.CASCADE, related_name="solicitacoes")
    tipo = models.CharField("perfil solicitado", max_length=13, choices=PerfilUsuario.Tipo.choices,
                            default=PerfilUsuario.Tipo.OPERADOR)
    postos = models.ManyToManyField(Posto, blank=True, related_name="+")
    unidades = models.ManyToManyField("Unidade", blank=True, related_name="+")
    justificativa = models.TextField()
    situacao = models.CharField(max_length=10, choices=Situacao.choices, default=Situacao.PENDENTE)
    criada_em = models.DateTimeField(auto_now_add=True)
    decidida_por = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    decidida_em = models.DateTimeField(null=True, blank=True)
    resposta = models.TextField(blank=True)
    history = HistoricalRecords(m2m_fields=[postos, unidades])

    class Meta:
        ordering = ["-criada_em"]
        verbose_name = "solicitação de acesso"
        verbose_name_plural = "solicitações de acesso"
        constraints = [models.UniqueConstraint(fields=["usuario"], condition=Q(situacao="pendente"),
                                               name="uma_solicitacao_pendente_por_usuario")]

    def __str__(self):
        return f"{self.usuario} – {self.get_tipo_display()} ({self.get_situacao_display()})"


# ================================================================ unidades e inventário anual (SERE)

class Unidade(models.Model):
    """Unidade responsável por salas e bens num inventário que usa unidades. Identificada pela sigla."""

    class Metodo(models.TextChoices):
        CEGA = "cega", "Sem lista (digita o que encontrar)"
        LISTA = "lista", "Com lista (marca encontrado/não encontrado)"

    inventario = models.ForeignKey(Inventario, on_delete=models.PROTECT, related_name="unidades")
    sigla = models.CharField(max_length=30)
    nome = models.CharField(max_length=200)
    secretaria = models.CharField(max_length=30, blank=True, help_text="Sigla da secretaria (ex.: SGAD).")
    superior = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="subordinadas")
    ativa = models.BooleanField(default=True)
    metodo = models.CharField("método do inventário físico", max_length=5, choices=Metodo.choices,
                              default=Metodo.CEGA)
    history = HistoricalRecords()

    class Meta:
        ordering = ["inventario", "sigla"]
        constraints = [models.UniqueConstraint(fields=["inventario", "sigla"], name="sigla_unica_no_inventario")]

    def __str__(self):
        return self.sigla


class MapeamentoUnidade(models.Model):
    """De-para entre o texto de unidade responsável herdado da planilha e uma unidade."""

    inventario = models.ForeignKey(Inventario, on_delete=models.CASCADE, related_name="mapeamentos_unidade")
    texto = models.CharField(max_length=255)
    unidade = models.ForeignKey(Unidade, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    history = HistoricalRecords()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["inventario", "texto"], name="mapeamento_unidade_unico")]


class Campanha(models.Model):
    """Inventário físico anual das unidades de um inventário."""

    inventario = models.ForeignKey(Inventario, on_delete=models.PROTECT, related_name="campanhas")
    ano = models.PositiveIntegerField()
    aberta_por = models.ForeignKey("auth.User", on_delete=models.PROTECT, related_name="+")
    aberta_em = models.DateTimeField(auto_now_add=True)
    encerrada_em = models.DateTimeField(null=True, blank=True)
    observacoes = models.TextField("observações", blank=True)
    history = HistoricalRecords()

    class Meta:
        ordering = ["inventario", "-ano"]
        constraints = [models.UniqueConstraint(fields=["inventario", "ano"], name="campanha_unica_por_ano")]

    def __str__(self):
        return f"Inventário físico {self.ano}"


class RelatorioUnidade(models.Model):
    """Inventário físico de uma unidade numa campanha: coleta, envio à CPAT e processamento."""

    class Situacao(models.TextChoices):
        ANDAMENTO = "andamento", "Em andamento"
        ENVIADO = "enviado", "Enviado à CPAT"
        DEVOLVIDO = "devolvido", "Devolvido à unidade"
        PROCESSADO = "processado", "Processado pela CPAT"

    campanha = models.ForeignKey(Campanha, on_delete=models.PROTECT, related_name="relatorios")
    unidade = models.ForeignKey(Unidade, on_delete=models.PROTECT, related_name="relatorios")
    metodo = models.CharField(max_length=5, choices=Unidade.Metodo.choices)
    situacao = models.CharField(max_length=10, choices=Situacao.choices, default=Situacao.ANDAMENTO)
    iniciado_por = models.ForeignKey("auth.User", on_delete=models.PROTECT, related_name="+")
    iniciado_em = models.DateTimeField(auto_now_add=True)
    enviado_por = models.ForeignKey("auth.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    enviado_em = models.DateTimeField(null=True, blank=True)
    chefe = models.CharField("chefe da unidade", max_length=200, blank=True)
    supervisor = models.CharField("supervisor do procedimento", max_length=200, blank=True)
    devolucao = models.TextField("motivo da devolução", blank=True)
    processado_por = models.ForeignKey("auth.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    processado_em = models.DateTimeField(null=True, blank=True)
    resultado = models.JSONField("resultado do processamento", default=dict, blank=True)
    history = HistoricalRecords()

    class Meta:
        ordering = ["campanha", "unidade__sigla"]
        verbose_name = "relatório de unidade"
        verbose_name_plural = "relatórios de unidade"
        constraints = [models.UniqueConstraint(fields=["campanha", "unidade"], name="um_relatorio_por_unidade_e_ano")]

    def __str__(self):
        return f"{self.unidade} – {self.campanha.ano}"

    @property
    def cega(self):
        return self.metodo == Unidade.Metodo.CEGA

    @property
    def editavel(self):
        return self.situacao in (self.Situacao.ANDAMENTO, self.Situacao.DEVOLVIDO)


class SalaConferida(models.Model):
    relatorio = models.ForeignKey(RelatorioUnidade, on_delete=models.CASCADE, related_name="salas_conferidas")
    local = models.ForeignKey(Local, on_delete=models.PROTECT, related_name="+")
    usuario = models.ForeignKey("auth.User", on_delete=models.PROTECT, related_name="+")
    momento = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["relatorio", "local"], name="sala_conferida_unica")]


class Observacao(models.Model):
    """O que a unidade viu numa sala. Positiva: o bem estava lá. Negativa: deveria estar e não estava
    (declarada no método com lista; deduzida no envio, no método sem lista). Sem etiqueta: numero vazio."""

    class Tipo(models.TextChoices):
        ENCONTRADO = "encontrado", "Encontrado"
        NAO_ENCONTRADO = "nao_encontrado", "Não encontrado"
        SEM_ETIQUETA = "sem_etiqueta", "Sem etiqueta"

    relatorio = models.ForeignKey(RelatorioUnidade, on_delete=models.CASCADE, related_name="observacoes")
    local = models.ForeignKey(Local, on_delete=models.PROTECT, related_name="+")
    tipo = models.CharField(max_length=14, choices=Tipo.choices)
    numero = models.PositiveIntegerField(null=True, blank=True)
    vinculo = models.ForeignKey(Vinculo, on_delete=models.SET_NULL, null=True, blank=True, related_name="observacoes_fisicas")
    deduzida = models.BooleanField(default=False, help_text="Negativa deduzida no envio (método sem lista).")
    confere = models.BooleanField(null=True, help_text="O bem corresponde à descrição cadastrada?")
    estado = models.CharField("estado observado", max_length=12, choices=Vinculo.Estado.choices, blank=True)
    responsavel = models.CharField("responsável observado", max_length=255, blank=True)
    descricao = models.TextField("descrição / observação", blank=True)
    usuario = models.ForeignKey("auth.User", on_delete=models.PROTECT, related_name="+")
    momento = models.DateTimeField()
    desfecho = models.CharField(max_length=30, blank=True, help_text="Preenchido no processamento.")

    class Meta:
        ordering = ["relatorio", "momento"]
        verbose_name = "observação"
        verbose_name_plural = "observações"


class BaixaParcial(models.Model):
    """Baixa de parte das peças de um bem registrado como conjunto (faqueiro, aparelho de jantar...).
    Contabilmente é uma reavaliação (reduz o valor do bem), não uma baixa. O valor baixado é pro rata:
    todas as peças valem o mesmo (valor ÷ total de peças × peças baixadas)."""
    vinculo = models.ForeignKey(Vinculo, on_delete=models.PROTECT, related_name="baixas_parciais")
    data = models.DateField("data")
    expediente = models.CharField("expediente", max_length=255,
                                  help_text="Expediente em que o posto informou a CPAT da baixa parcial.")
    pecas = models.CharField("peças baixadas", max_length=500)
    quantidade = models.PositiveIntegerField("quantidade de peças baixadas")
    total_pecas = models.PositiveIntegerField("total de peças antes da baixa")
    valor_antes = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    valor_baixado = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    valor_depois = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    descricao_antes = models.TextField()
    descricao_depois = models.TextField()
    observacoes = models.TextField(blank=True)
    registrado_em = models.DateTimeField(auto_now_add=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="+")
    history = HistoricalRecords()

    class Meta:
        ordering = ["data", "pk"]
        verbose_name = "baixa parcial"
        verbose_name_plural = "baixas parciais"

    def __str__(self):
        return f"{self.quantidade} de {self.total_pecas} peças – {self.data:%d/%m/%Y}"


class Transito(models.Model):
    """Transferência entre postos em duas etapas (Manual de Patrimônio e Inventário, versão 2022, item 10.7): a origem informa o envio; o bem continua
    ativo na origem, "em trânsito", até o posto de destino confirmar a chegada e escolher o inventário."""

    class Situacao(models.TextChoices):
        EM_TRANSITO = "em_transito", "Em trânsito"
        RECEBIDO = "recebido", "Recebido"
        CANCELADO = "cancelado", "Cancelado"

    vinculo = models.ForeignKey(Vinculo, on_delete=models.PROTECT, related_name="transitos",
                                verbose_name="bem na origem")
    posto_destino = models.ForeignKey(Posto, on_delete=models.PROTECT, related_name="transitos_a_receber")
    data_envio = models.DateField("data do envio")
    expediente = models.CharField("expediente de referência", max_length=255)
    situacao = models.CharField(max_length=12, choices=Situacao.choices, default=Situacao.EM_TRANSITO)
    observacoes_antes = models.TextField(blank=True, help_text="Observações do bem antes da anotação de trânsito.")
    enviado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+")
    concluido_em = models.DateTimeField(null=True, blank=True)
    concluido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="+")
    vinculo_destino = models.ForeignKey(Vinculo, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    motivo_cancelamento = models.TextField(blank=True)
    history = HistoricalRecords()

    class Meta:
        ordering = ["-data_envio", "-pk"]
        verbose_name = "bem em trânsito"
        verbose_name_plural = "bens em trânsito"
        constraints = [models.UniqueConstraint(fields=["vinculo"], condition=models.Q(situacao="em_transito"),
                                               name="um_transito_aberto_por_bem")]

    def __str__(self):
        return f"{self.vinculo} → {self.posto_destino} ({self.get_situacao_display()})"


class ImportacaoPlanilha(models.Model):
    """Registro da importação de uma planilha de patrimônio (modelo CPAT) e das ocorrências encontradas."""

    inventario = models.OneToOneField(Inventario, on_delete=models.CASCADE, related_name="importacao")
    arquivo = models.CharField(max_length=255)
    data = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="+")
    linhas_lidas = models.PositiveIntegerField(default=0)
    bens_importados = models.PositiveIntegerField(default=0)
    vagos_importados = models.PositiveIntegerField(default=0)
    contas_criadas = models.PositiveIntegerField(default=0)
    ocorrencias = models.JSONField(default=list, help_text="Lista de {categoria, numero, descricao, detalhe, importado}.")

    class Meta:
        verbose_name = "importação de planilha"
        verbose_name_plural = "importações de planilha"

    def __str__(self):
        return f"{self.inventario} – {self.arquivo}"
