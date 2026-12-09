import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from inventario.importacao.planilha import ErroImportacao, importar, registrar, relatorio_markdown


class Command(BaseCommand):
    help = "Importa uma planilha de patrimônio (modelo CPAT) para um inventário de um posto."

    def add_arguments(self, parser):
        parser.add_argument("arquivo")
        parser.add_argument("--posto", required=True, help='Nome do posto, ex.: "CG Londres"')
        parser.add_argument("--inventario", required=True, help='Nome do inventário, ex.: "Chancelaria"')
        parser.add_argument("--moeda", help="Código ISO; sobrepõe a célula E6")
        parser.add_argument("--relatorios", default="relatorios", help="Pasta de saída dos relatórios")
        parser.add_argument("--cidade", help="Cidade do posto (preenchida se estiver vazia)")
        parser.add_argument("--pais", help="País do posto (preenchido se estiver vazio)")
        parser.add_argument("--continente", help='Ex.: "América Central e Caribe" (preenchido se estiver vazio)')
        parser.add_argument("--sem-chancelaria", action="store_true",
                            help="Posto que não exige inventário Chancelaria (SERE)")
        parser.add_argument("--provisorio", action="store_true",
                            help="Cria o inventário como provisório (bloqueado até a liberação pela CPAT)")

    def handle(self, *args, **o):
        try:
            res = importar(o["arquivo"], o["posto"], o["inventario"], o.get("moeda"),
                           exige_chancelaria=not o["sem_chancelaria"], provisorio=o["provisorio"])
        except ErroImportacao as e:
            raise CommandError(str(e))
        from inventario.models import Posto
        registrar(res, Path(o["arquivo"]).name)
        posto = Posto.objects.get(nome=res.posto)
        mudou = False
        for campo in ("cidade", "pais", "continente"):
            if o.get(campo) and not getattr(posto, campo):
                setattr(posto, campo, o[campo])
                mudou = True
        if mudou:
            posto.full_clean()
            posto.save()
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
