"""Cadastro público, solicitação de perfil e decisão pela CPAT."""
from django import forms
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import pedidos_acesso as acessos
from .permissoes import eh_cpat, perfil
from .models import PerfilUsuario, Posto, SolicitacaoAcesso, Unidade


class CadastroForm(UserCreationForm):
    first_name = forms.CharField(label="Nome", max_length=150)
    last_name = forms.CharField(label="Sobrenome", max_length=150)
    email = forms.EmailField(label="E-mail institucional")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["first_name", "last_name", "email", "username"]

    def clean_email(self):
        e = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=e).exists():
            raise ValidationError("Já existe uma conta com este e-mail.")
        return e


def cadastro(request):
    if request.user.is_authenticated:
        return redirect("solicitar_acesso")
    form = CadastroForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        u = form.save()
        login(request, u)
        messages.success(request, "Conta criada. Você já pode consultar os inventários; para alterar, solicite um perfil.")
        return redirect("solicitar_acesso")
    return render(request, "inventario/cadastro.html", {"form": form})


@login_required
def solicitar_acesso(request):
    u = request.user
    pendente = u.solicitacoes.filter(situacao=SolicitacaoAcesso.Situacao.PENDENTE).first()
    if request.method == "POST" and not pendente:
        tipo = request.POST.get("tipo", PerfilUsuario.Tipo.OPERADOR)
        if tipo not in PerfilUsuario.Tipo.values:
            tipo = PerfilUsuario.Tipo.OPERADOR
        postos = list(Posto.objects.filter(pk__in=request.POST.getlist("postos")))
        unidades = list(Unidade.objects.filter(pk__in=request.POST.getlist("unidades"), ativa=True))
        try:
            acessos.solicitar(usuario=u, tipo=tipo, postos=postos, unidades=unidades,
                              justificativa=request.POST.get("justificativa", ""))
        except ValidationError as e:
            messages.error(request, "; ".join(e.messages))
        else:
            messages.success(request, "Solicitação enviada à CPAT.")
            return redirect("solicitar_acesso")
    p = perfil(u)
    return render(request, "inventario/solicitar_acesso.html", {
        "pendente": pendente, "historico": u.solicitacoes.prefetch_related("postos", "unidades").exclude(pk=getattr(pendente, "pk", None)),
        "perfil": p, "cpat": eh_cpat(u), "postos": Posto.objects.order_by("continente", "pais", "nome"),
        "meus_postos": set(p.postos.values_list("pk", flat=True)) if p else set(),
        "unidades": Unidade.objects.filter(ativa=True).order_by("sigla"),
        "minhas_unidades": set(p.unidades.values_list("pk", flat=True)) if p else set(),
    })


@login_required
def solicitacoes(request):
    if not eh_cpat(request.user):
        raise PermissionDenied
    S = SolicitacaoAcesso.Situacao
    base = SolicitacaoAcesso.objects.select_related("usuario__perfil", "decidida_por").prefetch_related("postos", "unidades", "usuario__perfil__postos", "usuario__perfil__unidades")
    return render(request, "inventario/solicitacoes.html", {
        "pendentes": base.filter(situacao=S.PENDENTE).order_by("criada_em"),
        "decididas": base.exclude(situacao=S.PENDENTE).order_by("-decidida_em")[:50],
    })


@login_required
@require_POST
def decidir(request, pk):
    if not eh_cpat(request.user):
        raise PermissionDenied
    sol = get_object_or_404(SolicitacaoAcesso, pk=pk)
    try:
        if request.POST.get("decisao") == "aprovar":
            acessos.aprovar(sol, por=request.user, resposta=request.POST.get("resposta", ""))
            messages.success(request, f"Acesso concedido a {sol.usuario.get_full_name() or sol.usuario}.")
        else:
            acessos.recusar(sol, por=request.user, resposta=request.POST.get("resposta", ""))
            messages.success(request, "Solicitação recusada.")
    except ValidationError as e:
        messages.error(request, "; ".join(e.messages))
    return redirect("solicitacoes")
