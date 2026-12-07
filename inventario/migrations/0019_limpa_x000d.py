"""Remove o "_x000D_" (quebra de linha do Windows gravada como texto pelo Excel) dos textos já importados."""
from django.db import migrations

CAMPOS = ("descricao", "observacoes", "localizacao", "responsavel", "expediente_incorporacao", "expediente_baixa")


def limpar(apps, schema_editor):
    Vinculo = apps.get_model("inventario", "Vinculo")
    from django.db.models import Q
    filtro = Q()
    for c in CAMPOS:
        filtro |= Q(**{f"{c}__contains": "_x000D_"})
    n = 0
    for v in Vinculo.objects.filter(filtro):
        novos = {c: (getattr(v, c) or "").replace("_x000D_", "").replace("\r", "").strip() for c in CAMPOS
                 if "_x000D_" in (getattr(v, c) or "")}
        Vinculo.objects.filter(pk=v.pk).update(**novos)
        n += 1
    if n:
        print(f"\n  _x000D_ removido de {n} bem(ns)")


class Migration(migrations.Migration):
    dependencies = [("inventario", "0018_terceiros_e_depreciacao")]
    operations = [migrations.RunPython(limpar, migrations.RunPython.noop)]
