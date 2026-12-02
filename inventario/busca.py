"""Busca sem diferenciar acentos nem maiúsculas.

O SQLite não sabe comparar "Políptico" com "poliptico". Registramos nele a função
sem_acento() e um lookup `__semacento` que compara as duas pontas normalizadas:
    Vinculo.objects.filter(descricao__semacento="poliptico")
"""
import unicodedata
from functools import lru_cache

from django.db.models import CharField, Lookup, TextField
from django.db.backends.signals import connection_created


@lru_cache(maxsize=65536)
def sem_acento(texto):
    if texto is None:
        return None
    decomposto = unicodedata.normalize("NFKD", str(texto))
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


def _escapar_like(texto):
    return texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@CharField.register_lookup
@TextField.register_lookup
class SemAcento(Lookup):
    lookup_name = "semacento"

    def get_db_prep_lookup(self, value, connection):
        return "%s", ["%" + _escapar_like(sem_acento(value)) + "%"]

    def as_sql(self, compiler, connection):
        lhs, lhs_params = self.process_lhs(compiler, connection)
        rhs, rhs_params = self.process_rhs(compiler, connection)
        if connection.vendor == "sqlite":
            return f"sem_acento({lhs}) LIKE {rhs} ESCAPE '\\'", lhs_params + rhs_params
        # outros bancos: sem a função, cai na comparação comum sem maiúsculas
        return f"UPPER({lhs}) LIKE UPPER({rhs})", lhs_params + rhs_params


def _registrar(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        connection.connection.create_function("sem_acento", 1, sem_acento, deterministic=True)


connection_created.connect(_registrar)
