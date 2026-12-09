"""Regras de acesso. Consulta: todos os usuários autenticados veem todos os postos.
Alterações: CPAT em qualquer posto; operador só nos postos indicados no seu perfil."""
from django.core.exceptions import PermissionDenied

from .models import PerfilUsuario, Posto


def perfil(user):
    try:
        return user.perfil
    except PerfilUsuario.DoesNotExist:
        return None


def eh_cpat(user):
    p = perfil(user)
    return user.is_superuser or (p is not None and p.tipo == PerfilUsuario.Tipo.CPAT)


def ve_efny(user):
    """Contabilidade dos postos não siafizados: só EFNY e CPAT."""
    p = perfil(user)
    return eh_cpat(user) or (p is not None and (p.efny or p.tipo == PerfilUsuario.Tipo.EFNY))


def exigir_efny(user):
    if not ve_efny(user):
        raise PermissionDenied("A contabilidade dos postos não siafizados é restrita ao EFNY e à CPAT.")


def postos_que_opera(user):
    if eh_cpat(user):
        return Posto.objects.all()
    return Posto.objects.filter(operadores__usuario=user)


def pode_operar(user, alvo):
    """`alvo`: posto ou inventário. Inventário provisório não admite operações, nem da CPAT."""
    from .models import Inventario
    if isinstance(alvo, Inventario):
        if alvo.provisorio:
            return False
        alvo = alvo.posto
    return eh_cpat(user) or alvo.operadores.filter(usuario=user).exists()


def exigir_operacao(user, alvo):
    from .models import Inventario
    if isinstance(alvo, Inventario) and alvo.provisorio:
        raise PermissionDenied("Inventário provisório: as operações ficam bloqueadas até a liberação pela CPAT.")
    if not pode_operar(user, alvo):
        raise PermissionDenied("Você pode consultar este posto, mas não alterar seus inventários.")


def unidades_que_inventaria(user):
    """Unidades cujo inventário físico anual o usuário pode fazer (CPAT: todas)."""
    from .models import Unidade
    if eh_cpat(user):
        return Unidade.objects.filter(ativa=True)
    p = perfil(user)
    return p.unidades.filter(ativa=True) if p else Unidade.objects.none()


def pode_inventariar(user, unidade):
    return eh_cpat(user) or unidades_que_inventaria(user).filter(pk=unidade.pk).exists()


def exigir_cpat(user):
    if not eh_cpat(user):
        raise PermissionDenied("Só a CPAT pode fazer isto.")
