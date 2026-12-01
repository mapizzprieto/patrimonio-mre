from django.db import migrations


def renomear(apps, schema_editor):
    Inventario = apps.get_model("inventario", "Inventario")
    Inventario.objects.filter(posto__nome="SERE", nome="SERE").update(nome="Inventário Geral")


def voltar(apps, schema_editor):
    Inventario = apps.get_model("inventario", "Inventario")
    Inventario.objects.filter(posto__nome="SERE", nome="Inventário Geral").update(nome="SERE")


class Migration(migrations.Migration):
    dependencies = [("inventario", "0010_solicitacao_acesso")]
    operations = [migrations.RunPython(renomear, voltar)]
