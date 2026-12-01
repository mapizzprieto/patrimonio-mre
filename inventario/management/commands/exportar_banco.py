"""Cópia de segurança do banco: um .zip datado com uma cópia consistente do SQLite.

Uso no servidor:  python manage.py exportar_banco
Gera ~/backups/patrimonio-AAAAMMDD-HHMM.zip (baixe pela aba Files e guarde fora do PythonAnywhere).
Mantém só as N cópias mais recentes na pasta (padrão: 3), para não estourar a cota.
"""
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Gera uma cópia compactada e datada do banco (backup)."

    def add_arguments(self, p):
        p.add_argument("--pasta", default=str(Path.home() / "backups"))
        p.add_argument("--manter", type=int, default=3, help="quantas cópias manter na pasta")

    def handle(self, pasta, manter, **o):
        origem = Path(settings.DATABASES["default"]["NAME"])
        pasta = Path(pasta)
        pasta.mkdir(parents=True, exist_ok=True)
        nome = f"patrimonio-{datetime.now():%Y%m%d-%H%M}"
        temp = pasta / f"{nome}.sqlite3"
        destino = pasta / f"{nome}.zip"
        fonte = sqlite3.connect(origem)
        copia = sqlite3.connect(temp)
        fonte.backup(copia)  # cópia consistente mesmo com o site no ar
        copia.close()
        fonte.close()
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(temp, "db.sqlite3")
        temp.unlink()
        antigas = sorted(pasta.glob("patrimonio-*.zip"))[:-manter] if manter > 0 else []
        for a in antigas:
            a.unlink()
        self.stdout.write(f"Cópia gerada: {destino} ({destino.stat().st_size / 1e6:.1f} MB)"
                          + (f"; {len(antigas)} cópia(s) antiga(s) apagada(s)" if antigas else ""))
