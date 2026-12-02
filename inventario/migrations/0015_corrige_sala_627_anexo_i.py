"""Corrige a sala criada no teste de verificação parcial com a grafia "Anexo I · 6 · Sala 627":
passa a ser Anexo I · 6º andar · 627, como as demais salas do andar. Se a sala 627 já existir com a
grafia certa, a outra é incorporada a ela (bens, leituras, de-para, salas conferidas e observações)
e excluída."""
from django.db import migrations

ALVO = ("Anexo I", "6º andar", "627")


def corrigir(apps, schema_editor):
    from simple_history.utils import bulk_update_with_history
    from inventario.locais import _chave_campo
    from inventario.models import Local, Vinculo, Leitura, MapeamentoLocalizacao, SalaConferida, Observacao

    chave = (_chave_campo("predio", ALVO[0]), _chave_campo("andar", ALVO[1]), _chave_campo("sala", ALVO[2]))
    por_inventario = {}
    for l in Local.objects.filter(sala__icontains="627"):
        if (_chave_campo("predio", l.predio), _chave_campo("andar", l.andar), _chave_campo("sala", l.sala)) == chave:
            por_inventario.setdefault(l.inventario_id, []).append(l)

    from inventario.models import Inventario
    sere = Inventario.objects.filter(posto__nome="SERE", usa_unidades=True).first()
    if sere and sere.pk not in por_inventario:
        Local.objects.create(inventario=sere, predio=ALVO[0], andar=ALVO[1], sala=ALVO[2])
        print("\n  Sala criada: " + " · ".join(ALVO))

    for inv_id, locais in por_inventario.items():
        certo = next((l for l in locais if (l.predio, l.andar, l.sala) == ALVO), None)
        if certo is None:
            certo = locais[0]
            print(f"\n  Sala {certo.pk} renomeada: {certo.predio} · {certo.andar} · {certo.sala} → {' · '.join(ALVO)}")
            certo.predio, certo.andar, certo.sala = ALVO
            certo._change_reason = "Correção da grafia da sala"
            certo.save()
        for errado in locais:
            if errado.pk == certo.pk:
                continue
            vinculos = list(Vinculo.objects.filter(local=errado))
            for v in vinculos:
                v.local = certo
            if vinculos:
                bulk_update_with_history(vinculos, Vinculo, ["local"], default_change_reason="Correção da grafia da sala")
            Leitura.objects.filter(local=errado).update(local=certo)
            for le in Leitura.objects.exclude(alteracoes={}).exclude(alteracoes__isnull=True):
                alt = le.alteracoes or {}
                mudou = False
                for k in ("antes", "depois"):
                    if isinstance(alt.get("local_id"), dict) and alt["local_id"].get(k) == errado.pk:
                        alt["local_id"][k] = certo.pk
                        mudou = True
                if mudou:
                    Leitura.objects.filter(pk=le.pk).update(alteracoes=alt)
            MapeamentoLocalizacao.objects.filter(local=errado).update(local=certo)
            for sc in SalaConferida.objects.filter(local=errado):
                if SalaConferida.objects.filter(relatorio_id=sc.relatorio_id, local=certo).exists():
                    sc.delete()
                else:
                    SalaConferida.objects.filter(pk=sc.pk).update(local=certo)
            Observacao.objects.filter(local=errado).update(local=certo)
            if certo.unidade_id is None and errado.unidade_id:
                certo.unidade_id = errado.unidade_id
                certo.save()
            print(f"\n  Sala {errado.pk} ({errado.predio} · {errado.andar} · {errado.sala}) incorporada à sala {certo.pk}; "
                  f"{len(vinculos)} bem(ns) movido(s)")
            errado.delete()


class Migration(migrations.Migration):
    dependencies = [("inventario", "0014_historico_verificacao_sem_retrato")]
    operations = [migrations.RunPython(corrigir, migrations.RunPython.noop)]
