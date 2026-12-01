"""Marca o Inventário Geral da SERE como usuário de unidades e cadastra as unidades da lista de lotações."""
import csv
from pathlib import Path

from django.db import migrations

ARQUIVO = Path(__file__).resolve().parent.parent / "dados" / "unidades_sere.csv"


def carregar(apps, schema_editor):
    Inventario = apps.get_model("inventario", "Inventario")
    Unidade = apps.get_model("inventario", "Unidade")
    inv = Inventario.objects.filter(posto__nome="SERE").order_by("pk").first()
    if inv is None:
        return
    inv.usa_unidades = True
    inv.save(update_fields=["usa_unidades"])
    linhas = list(csv.DictReader(ARQUIVO.open(encoding="utf-8")))
    por_sigla = {}
    for l in linhas:
        u, _ = Unidade.objects.get_or_create(inventario=inv, sigla=l["sigla"],
                                             defaults={"nome": l["nome"], "secretaria": l["secretaria"]})
        por_sigla[u.sigla] = u
    if "CPAT" not in por_sigla:
        por_sigla["CPAT"] = Unidade.objects.create(inventario=inv, sigla="CPAT", nome="Coordenação de Patrimônio")
    for l in linhas:
        if l["superior"] and l["superior"] in por_sigla:
            u = por_sigla[l["sigla"]]
            u.superior = por_sigla[l["superior"]]
            u.save(update_fields=["superior"])


class Migration(migrations.Migration):
    dependencies = [("inventario", "0012_unidades_e_inventario_anual")]
    operations = [migrations.RunPython(carregar, migrations.RunPython.noop)]
