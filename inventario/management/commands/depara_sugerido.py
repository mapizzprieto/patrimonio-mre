from django.core.management.base import BaseCommand, CommandError

from inventario import locais as lc
from inventario.models import Inventario


class Command(BaseCommand):
    help = ("Cria locais e de-para a partir das sugestões automáticas para os textos de localização ainda sem "
            "de-para de um inventário. Por padrão só usa sugestões reconhecidas (com prédio ou andar); "
            "os demais textos ficam para decisão manual.")

    def add_arguments(self, parser):
        parser.add_argument("--posto", required=True)
        parser.add_argument("--inventario", required=True)
        parser.add_argument("--todos", action="store_true", help="Usar também a sugestão genérica (texto inteiro como sala)")
        parser.add_argument("--aplicar", action="store_true", help="Aplicar o de-para aos bens em seguida")

    def handle(self, *a, posto, inventario, todos, aplicar, **o):
        try:
            inv = Inventario.objects.get(posto__nome=posto, nome=inventario)
        except Inventario.DoesNotExist:
            raise CommandError(f"Inventário {posto} / {inventario} não encontrado.")
        criados = pulados = 0
        antes = inv.locais.count()
        for t in lc.textos_legados(inv):
            if t["mapa"]:
                continue
            sg = t["sugestao"]
            if not todos and not (sg["predio"] or sg["andar"]):
                pulados += 1
                self.stdout.write(f"  sem padrão reconhecido, fica para decisão manual: {t['texto']!r} ({t['total']} bens)")
                continue
            lc.salvar_mapeamento(inv, t["texto"], local=lc.criar_local(inv, sg["predio"], sg["andar"], sg["sala"]))
            criados += 1
        self.stdout.write(self.style.SUCCESS(
            f"{criados} textos com de-para criado; {inv.locais.count() - antes} locais novos; {pulados} textos pendentes."))
        if aplicar:
            self.stdout.write(self.style.SUCCESS(f"{lc.aplicar_mapeamentos(inv)} bens receberam local."))
