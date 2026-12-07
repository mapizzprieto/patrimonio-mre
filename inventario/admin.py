from datetime import date

from django.contrib import admin
from django.db.models import Q
from django.urls import reverse
from django.utils.html import format_html
from simple_history.admin import SimpleHistoryAdmin

from .models import BaixaParcial, CHANCELARIA, Bem, Conta, FuncaoPosto, Inventario, Leitura, Local, Numero, Posto, SemEtiqueta, Verificacao, Vinculo


# ---------------------------------------------------------------- Posto

class FuncaoPostoInline(admin.TabularInline):
    model = FuncaoPosto
    extra = 0


class InventarioInline(admin.TabularInline):
    model = Inventario
    extra = 0
    fields = ["nome", "moeda", "residencia"]
    show_change_link = True


@admin.register(Posto)
class PostoAdmin(SimpleHistoryAdmin):
    list_display = ["nome", "siafizado", "exige_chancelaria", "cidade", "pais", "continente", "tem_chancelaria"]
    list_filter = ["siafizado", "continente"]
    search_fields = ["nome", "cidade", "pais"]
    inlines = [InventarioInline, FuncaoPostoInline]

    @admin.display(boolean=True, description="Chancelaria?")
    def tem_chancelaria(self, obj):
        return obj.tem_chancelaria


# ---------------------------------------------------------------- Inventário + operações

@admin.register(Inventario)
class InventarioAdmin(SimpleHistoryAdmin):
    list_display = ["posto", "nome", "moeda", "residencia", "qtd_numeros", "proximo_numero", "operacoes"]
    list_filter = ["moeda", "posto"]
    search_fields = ["nome", "posto__nome"]

    @admin.display(description="números registrados")
    def qtd_numeros(self, obj):
        return obj.numeros.count()

    @admin.display(description="próximo número")
    def proximo_numero(self, obj):
        return obj.proximo_numero()

    @admin.display(description="")
    def operacoes(self, obj):
        return format_html('<a href="{}">abrir no sistema</a>', reverse("inventario", args=[obj.pk]))

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.nome == CHANCELARIA:
            return False
        return super().has_delete_permission(request, obj)

    def view_on_site(self, obj):
        return reverse("inventario", args=[obj.pk])


# ---------------------------------------------------------------- Conta, Bem, Número

@admin.register(Conta)
class ContaAdmin(admin.ModelAdmin):
    list_display = ["codigo", "descricao", "grupo_antigo"]
    search_fields = ["codigo", "descricao", "grupo_antigo"]


class VinculoInline(admin.TabularInline):
    model = Vinculo
    extra = 0
    fields = ["numero", "forma_incorporacao", "data_incorporacao", "data_baixa", "motivo_baixa", "descricao"]
    readonly_fields = fields
    show_change_link = True
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Bem)
class BemAdmin(SimpleHistoryAdmin):
    list_display = ["id", "conta", "descricao_atual"]
    list_filter = ["conta"]
    search_fields = ["vinculos__descricao", "=vinculos__numero__numero"]
    autocomplete_fields = ["conta"]
    readonly_fields = ["primeira_incorporacao"]
    inlines = [VinculoInline]

    @admin.display(description="descrição (vínculo atual)")
    def descricao_atual(self, obj):
        v = obj.vinculo_atual
        return v.descricao[:80] if v else ""

    def has_add_permission(self, request):
        return False  # bens entram pelas operações de incorporação


class VagoFilter(admin.SimpleListFilter):
    title = "situação do número"
    parameter_name = "vago"

    def lookups(self, request, model_admin):
        return [("sim", "Vago"), ("nao", "Usado por bem")]

    def queryset(self, request, qs):
        if self.value() == "sim":
            return qs.filter(bem__isnull=True)
        if self.value() == "nao":
            return qs.filter(bem__isnull=False)
        return qs


@admin.register(Numero)
class NumeroAdmin(SimpleHistoryAdmin):
    list_display = ["inventario", "numero", "vago", "bem", "observacao"]
    list_filter = [VagoFilter, "inventario__posto", "inventario"]
    search_fields = ["=numero", "observacao"]
    readonly_fields = ["inventario", "numero", "bem"]
    list_select_related = ["inventario__posto", "bem"]

    @admin.display(boolean=True)
    def vago(self, obj):
        return obj.vago

    def has_add_permission(self, request):
        return False  # números são atribuídos pelas operações; vagos por "Registrar número vago"


# ---------------------------------------------------------------- Vínculo

class SituacaoFilter(admin.SimpleListFilter):
    title = "situação hoje"
    parameter_name = "situacao"

    def lookups(self, request, model_admin):
        return [("ativo", "Ativo"), ("baixado", "Baixado"), ("nao_incorporado", "Não incorporado")]

    def queryset(self, request, qs):
        hoje = date.today()
        if self.value() == "ativo":
            return qs.filter(data_incorporacao__lte=hoje).filter(Q(data_baixa__isnull=True) | Q(data_baixa__gt=hoje))
        if self.value() == "baixado":
            return qs.filter(data_baixa__lte=hoje)
        if self.value() == "nao_incorporado":
            return qs.filter(data_incorporacao__gt=hoje)
        return qs


@admin.register(Vinculo)
class VinculoAdmin(SimpleHistoryAdmin):
    list_display = ["inventario", "num", "descricao_curta", "conta", "estado", "data_incorporacao",
                    "forma_incorporacao", "data_baixa", "situacao_hoje"]
    list_filter = [SituacaoFilter, "numero__inventario__posto", "numero__inventario", "estado",
                   "forma_incorporacao", "motivo_baixa", "bem__conta"]
    search_fields = ["descricao", "localizacao", "responsavel", "observacoes", "expediente_incorporacao",
                     "expediente_baixa", "=numero__numero"]
    list_select_related = ["numero__inventario__posto", "bem__conta"]
    date_hierarchy = "data_incorporacao"
    list_per_page = 50
    fieldsets = [
        (None, {"fields": ["bem", "numero", "descricao", "estado", "valor_inicial"]}),
        ("Incorporação", {"fields": ["forma_incorporacao", "data_incorporacao", "expediente_incorporacao",
                                     "vinculo_origem"]}),
        ("Controle", {"fields": ["local", "localizacao", "responsavel", "observacoes"]}),
        ("Baixa", {"fields": ["data_baixa", "expediente_baixa", "motivo_baixa"]}),
    ]

    def has_add_permission(self, request):
        return False  # vínculos nascem das operações (incorporar, transferir, reincorporar)

    def get_readonly_fields(self, request, obj=None):
        campos = ["bem", "numero", "forma_incorporacao", "vinculo_origem", "motivo_baixa"]
        if obj is not None:
            # baixa só por operação; correção de baixa já feita é permitida, exceto se ligada a transferência
            if obj.data_baixa is None or hasattr(obj, "vinculo_seguinte"):
                campos += ["data_baixa", "expediente_baixa"]
            if obj.forma_incorporacao == Vinculo.Forma.TRANSFERENCIA:
                campos += ["data_incorporacao", "expediente_incorporacao"]
        return campos

    def view_on_site(self, obj):
        return reverse("ficha", args=[obj.pk])

    @admin.display(description="inventário", ordering="numero__inventario__nome")
    def inventario(self, obj):
        return obj.numero.inventario

    @admin.display(description="nº", ordering="numero__numero")
    def num(self, obj):
        return obj.numero.numero

    @admin.display(description="descrição")
    def descricao_curta(self, obj):
        return obj.descricao[:70]

    @admin.display(description="conta", ordering="bem__conta__codigo")
    def conta(self, obj):
        return obj.bem.conta.codigo if obj.bem.conta_id else "—"

    @admin.display(description="situação")
    def situacao_hoje(self, obj):
        return obj.situacao()


# ---------------------------------------------------------------- usuários e perfis

from django.contrib.auth.admin import UserAdmin  # noqa: E402
from django.contrib.auth.models import User  # noqa: E402

from .models import PerfilUsuario  # noqa: E402


class PerfilInline(admin.StackedInline):
    model = PerfilUsuario
    can_delete = False
    filter_horizontal = ["postos"]
    verbose_name_plural = "perfil no sistema de patrimônio"


class UsuarioAdmin(UserAdmin):
    inlines = [PerfilInline]
    list_display = ["username", "first_name", "last_name", "perfil_tipo", "postos_txt", "is_active"]

    @admin.display(description="perfil")
    def perfil_tipo(self, obj):
        p = getattr(obj, "perfil", None)
        return p.get_tipo_display() if p else ("superusuário" if obj.is_superuser else "—")

    @admin.display(description="postos")
    def postos_txt(self, obj):
        p = getattr(obj, "perfil", None)
        return ", ".join(str(x) for x in p.postos.all()) if p else ""


admin.site.unregister(User)
admin.site.register(User, UsuarioAdmin)


@admin.register(Local)
class LocalAdmin(SimpleHistoryAdmin):
    list_display = ["inventario", "predio", "andar", "sala"]
    list_filter = ["inventario__posto", "inventario"]
    search_fields = ["predio", "andar", "sala"]


class LeituraInline(admin.TabularInline):
    model = Leitura
    extra = 0
    fields = ["numero", "local", "resultado", "nao_confere", "outro_inventario", "duplicata_de", "resolvido", "usuario", "momento"]
    readonly_fields = fields
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Verificacao)
class VerificacaoAdmin(SimpleHistoryAdmin):
    list_display = ["inventario", "situacao", "aberta_em", "encerrada_em", "resultados_aplicados_em"]
    list_filter = ["situacao", "inventario__posto"]
    readonly_fields = ["relatorio"]

    def view_on_site(self, obj):
        return reverse("verificacao", args=[obj.pk])


@admin.register(Leitura)
class LeituraAdmin(admin.ModelAdmin):
    list_display = ["verificacao", "numero", "local", "resultado", "nao_confere", "outro_inventario", "resolvido", "usuario", "momento"]
    list_filter = ["resultado", "nao_confere", "outro_inventario", "resolvido"]
    raw_id_fields = ["vinculo", "duplicata_de", "local", "verificacao"]


@admin.register(SemEtiqueta)
class SemEtiquetaAdmin(admin.ModelAdmin):
    list_display = ["verificacao", "descricao", "local", "vinculo_identificado", "resolvido"]
    raw_id_fields = ["vinculo_identificado", "origem_leitura", "local", "verificacao"]


from .models import SolicitacaoAcesso  # noqa: E402


@admin.register(SolicitacaoAcesso)
class SolicitacaoAcessoAdmin(SimpleHistoryAdmin):
    list_display = ["usuario", "tipo", "situacao", "criada_em", "decidida_por", "decidida_em"]
    list_filter = ["situacao", "tipo"]
    filter_horizontal = ["postos"]


from .models import Campanha, RelatorioUnidade, Unidade  # noqa: E402


@admin.register(Unidade)
class UnidadeAdmin(SimpleHistoryAdmin):
    list_display = ["sigla", "nome", "secretaria", "superior", "metodo", "ativa", "inventario"]
    list_filter = ["inventario", "ativa", "metodo", "secretaria"]
    search_fields = ["sigla", "nome"]


@admin.register(Campanha)
class CampanhaAdmin(SimpleHistoryAdmin):
    list_display = ["inventario", "ano", "aberta_em", "encerrada_em"]


@admin.register(RelatorioUnidade)
class RelatorioUnidadeAdmin(SimpleHistoryAdmin):
    list_display = ["campanha", "unidade", "metodo", "situacao", "enviado_em", "processado_em"]
    list_filter = ["campanha", "situacao", "metodo"]


@admin.register(BaixaParcial)
class BaixaParcialAdmin(SimpleHistoryAdmin):
    list_display = ("vinculo", "data", "quantidade", "total_pecas", "valor_baixado", "expediente")
    search_fields = ("vinculo__descricao", "expediente", "pecas")
    raw_id_fields = ("vinculo",)
