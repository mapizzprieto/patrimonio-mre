"""Cadastro, solicitação e concessão de perfis de acesso."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import PerfilUsuario, SolicitacaoAcesso

T = PerfilUsuario.Tipo
S = SolicitacaoAcesso.Situacao


@transaction.atomic
def solicitar(*, usuario, tipo, postos, justificativa, unidades=()):
    if usuario.solicitacoes.filter(situacao=S.PENDENTE).exists():
        raise ValidationError("Você já tem uma solicitação pendente.")
    if tipo == T.OPERADOR and not postos:
        raise ValidationError("Indique ao menos um posto.")
    if tipo == T.INVENTARIANTE and not unidades:
        raise ValidationError("Indique ao menos uma unidade.")
    if not justificativa.strip():
        raise ValidationError("Explique o motivo do pedido.")
    sol = SolicitacaoAcesso.objects.create(usuario=usuario, tipo=tipo, justificativa=justificativa.strip())
    if tipo == T.OPERADOR:
        sol.postos.set(postos)
    if tipo == T.INVENTARIANTE:
        sol.unidades.set(unidades)
    return sol


@transaction.atomic
def aprovar(sol, *, por, resposta=""):
    """Cria ou amplia o perfil: CPAT vira CPAT; operador recebe os postos pedidos, além dos que já tinha.
    Um perfil CPAT nunca é rebaixado por aprovação de pedido de operador."""
    if sol.situacao != S.PENDENTE:
        raise ValidationError("Esta solicitação já foi decidida.")
    novo = not PerfilUsuario.objects.filter(usuario=sol.usuario).exists()
    perfil, _ = PerfilUsuario.objects.get_or_create(usuario=sol.usuario, defaults={"tipo": sol.tipo})
    if sol.tipo == T.CPAT:
        perfil.tipo = T.CPAT
        perfil.save()
    elif sol.tipo == T.INVENTARIANTE:
        perfil.unidades.add(*sol.unidades.all())
    elif sol.tipo == T.EFNY:
        perfil.efny = True  # quem já tinha outro perfil continua com ele e ganha o acesso EFNY
        perfil.save()
    else:
        if perfil.tipo in (T.INVENTARIANTE, T.EFNY) and not novo:
            perfil.tipo = T.OPERADOR  # operador também pode ser inventariante; as unidades continuam
            perfil.save()
        perfil.postos.add(*sol.postos.all())
    sol.situacao, sol.decidida_por, sol.decidida_em, sol.resposta = S.APROVADA, por, timezone.now(), resposta.strip()
    sol.save()
    return perfil


@transaction.atomic
def recusar(sol, *, por, resposta):
    if sol.situacao != S.PENDENTE:
        raise ValidationError("Esta solicitação já foi decidida.")
    if not resposta.strip():
        raise ValidationError("Informe o motivo da recusa; o solicitante verá esta resposta.")
    sol.situacao, sol.decidida_por, sol.decidida_em, sol.resposta = S.RECUSADA, por, timezone.now(), resposta.strip()
    sol.save()
