from django import template

from ..acesso import eh_cpat, postos_que_opera
from ..views import moeda as _moeda

register = template.Library()


@register.filter
def moeda(valor, cod):
    return _moeda(valor, cod)


@register.filter
def situacao(vinculo):
    return vinculo.situacao()


@register.simple_tag
def meus_postos(user):
    return postos_que_opera(user) if not eh_cpat(user) else []


@register.filter
def cpat(user):
    return eh_cpat(user)


@register.simple_tag
def solicitacoes_pendentes(user):
    from ..models import SolicitacaoAcesso
    return SolicitacaoAcesso.objects.filter(situacao="pendente").count() if eh_cpat(user) else 0


@register.filter
def sem_perfil(user):
    from ..acesso import perfil
    return not user.is_superuser and perfil(user) is None


@register.simple_tag
def inventarios_anuais(user):
    """Inventários em que o usuário é inventariante de alguma unidade (não CPAT)."""
    from ..acesso import perfil
    from ..models import Inventario
    p = perfil(user)
    if p is None or eh_cpat(user):
        return []
    return list(Inventario.objects.filter(unidades__inventariantes=p).distinct())
