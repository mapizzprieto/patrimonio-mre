"""Compacta o banco SQLite (VACUUM): devolve ao disco o espaço de registros apagados.

Uso no servidor (de preferência com pouco uso do site):  python manage.py compactar_banco
Também remove o histórico de verificações físicas que já não existem (eram testes; cada registro
guardava uma cópia inteira do relatório).
"""
import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Remove histórico de verificações apagadas e compacta o banco (VACUUM)."

    def handle(self, **o):
        caminho = Path(settings.DATABASES["default"]["NAME"])
        antes = caminho.stat().st_size
        with connection.cursor() as c:
            c.execute("DELETE FROM inventario_historicalverificacao "
                      "WHERE id NOT IN (SELECT id FROM inventario_verificacao)")
            removidos = c.rowcount
        connection.close()
        con = sqlite3.connect(caminho)
        con.execute("VACUUM")
        con.close()
        depois = caminho.stat().st_size
        self.stdout.write(f"Histórico removido: {removidos} registro(s). "
                          f"Banco: {antes / 1e6:.0f} MB → {depois / 1e6:.0f} MB.")
