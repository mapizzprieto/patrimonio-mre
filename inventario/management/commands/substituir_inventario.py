"""Substitui todos os bens de um inventário pelos de uma planilha nova.

Mantém o inventário, os locais e o de-para de localizações (reaplicado ao final). Apaga números,
vínculos e bens do inventário, com o respectivo histórico: a carga anterior era só importação, não
operações registradas no sistema. Recusa se houver verificação física ou bem ligado a outro inventário.
Tudo numa transação: se algo falhar, nada muda.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from inventario.importacao.planilha import ErroImportacao, importar, relatorio_markdown
from inventario.locais import aplicar_mapeamentos
from inventario.models import Bem, Inventario, Numero, Verificacao, Vinculo


class Command(BaseCommand):
    help = "Substitui os bens de um inventário pelos de uma planilha (mantém locais e de-para)."

    def add_arguments(self, p):
        p.add_argument("arquivo")
        p.add_argument("--posto", required=True)
        p.add_argument("--inventario", required=True)
        p.add_argument("--moeda")
        p.add_argument("--relatorio", help="arquivo .md para o relatório de ocorrências")

    @transaction.atomic
    def handle(self, arquivo, posto, inventario, moeda, relatorio, **o):
        try:
            inv = Inventario.objects.get(posto__nome=posto, nome=inventario)
        except Inventario.DoesNotExist:
            raise CommandError(f"Inventário {posto} / {inventario} não existe.")
        if Verificacao.objects.filter(inventario=inv).exists():
            raise CommandError("O inventário tem verificação física registrada; substituição recusada.")
        vinc = Vinculo.objects.filter(numero__inventario=inv)
        bens = Bem.objects.filter(vinculos__numero__inventario=inv).distinct()
        if Vinculo.objects.filter(bem__in=bens).exclude(numero__inventario=inv).exists():
            raise CommandError("Há bens deste inventário com vínculo em outro inventário; substituição recusada.")
        if Vinculo.objects.filter(vinculo_origem__in=vinc).exclude(numero__inventario=inv).exists():
            raise CommandError("Há transferências ligadas a vínculos deste inventário; substituição recusada.")

        ids_v = list(vinc.values_list("pk", flat=True))
        ids_n = list(Numero.objects.filter(inventario=inv).values_list("pk", flat=True))
        ids_b = list(bens.values_list("pk", flat=True))
        antes = len(ids_n)
        for modelo, ids in ((Vinculo, ids_v), (Numero, ids_n), (Bem, ids_b)):
            for i in range(0, len(ids), 5000):
                lote = ids[i:i + 5000]
                modelo.history.filter(id__in=lote).delete()
                modelo.objects.filter(pk__in=lote)._raw_delete(modelo.objects.db)
        self.stdout.write(f"Removidos: {antes} números, {len(ids_v)} vínculos, {len(ids_b)} bens.")

        try:
            res = importar(Path(arquivo), posto, inventario, moeda=moeda or inv.moeda)
        except ErroImportacao as e:
            raise CommandError(str(e))
        n = aplicar_mapeamentos(inv)
        self.stdout.write(f"Importados: {res.bens_importados} bens, {res.vagos_importados} vagos "
                          f"({res.linhas_lidas} linhas). Locais atribuídos pelo de-para: {n}.")
        if relatorio:
            Path(relatorio).write_text(relatorio_markdown(res), encoding="utf-8")
            self.stdout.write(f"Relatório: {relatorio}")
