from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from inventario.models import PerfilUsuario, Posto

DEMO = [
    ("cpat.demo", "CPAT", "Demonstração", PerfilUsuario.Tipo.CPAT, []),
    ("gestor.cglondres", "Gestor", "CG Londres", PerfilUsuario.Tipo.OPERADOR, ["CG Londres"]),
    ("gestor.elondres", "Gestor", "E Londres", PerfilUsuario.Tipo.OPERADOR, ["E Londres"]),
]


class Command(BaseCommand):
    help = "Cria (ou atualiza) usuários de demonstração: um da CPAT e um operador por posto de Londres."

    def add_arguments(self, parser):
        parser.add_argument("--senha", required=True, help="Senha comum aos usuários de demonstração")

    def handle(self, *args, senha, **o):
        for login, nome, sobrenome, tipo, postos in DEMO:
            u, _ = User.objects.get_or_create(username=login)
            u.first_name, u.last_name = nome, sobrenome
            u.is_staff = False
            u.set_password(senha)
            u.save()
            p, _ = PerfilUsuario.objects.get_or_create(usuario=u)
            p.tipo = tipo
            p.save()
            objs = []
            for nome_posto in postos:
                try:
                    objs.append(Posto.objects.get(nome=nome_posto))
                except Posto.DoesNotExist:
                    raise CommandError(f"Posto '{nome_posto}' não existe.")
            p.postos.set(objs)
            self.stdout.write(f"{login}: {p.get_tipo_display()} {', '.join(postos)}")
