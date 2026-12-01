import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from inventario.importacao.planilha import ErroImportacao, importar, relatorio_markdown


class Command(BaseCommand):
    help = "Importa uma planilha de patrimônio (modelo CPAT) para um inventário de um posto."

    def add_arguments(self, parser):
        parser.add_argument("arquivo")
        parser.add_argument("--posto", required=True, help='Nome do posto, ex.: "CG Londres"')
        parser.add_argument("--inventario", required=True, help='Nome do inventário, ex.: "Chancelaria"')
        parser.add_argument("--moeda", help="Código ISO; sobrepõe a célula E6")
        parser.add_argument("--relatorios", default="relatorios", help="Pasta de saída dos relatórios")
        parser.add_argument("--sem-chancelaria", action="store_true",
                            help="Posto que não exige inventário Chancelaria (SERE)")

    def handle(self, *args, **o):
        try:
            res = importar(o["arquivo"], o["posto"], o["inventario"], o.get("moeda"),
                           exige_chancelaria=not o["sem_chancelaria"])
        except ErroImportacao as e:
            raise CommandError(str(e))
        pasta = Path(o["relatorios"])
        pasta.mkdir(parents=True, exist_ok=True)
        base = f"{res.posto} - {res.inventario}".replace("/", "-")
        (pasta / f"{base}.md").write_text(relatorio_markdown(res), encoding="utf-8")
        with open(pasta / f"{base}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["categoria", "numero", "descricao", "detalhe", "linha_importada"])
            for oc in res.ocorrencias:
                w.writerow([oc.categoria, oc.numero, oc.descricao, oc.detalhe, "sim" if oc.importado else "não"])
        self.stdout.write(self.style.SUCCESS(
            f"{res.posto} / {res.inventario}: {res.linhas_lidas} linhas, {res.bens_importados} bens, "
            f"{res.vagos_importados} vagos, {len(res.ocorrencias)} ocorrências → {pasta / base}.md"
        ))
