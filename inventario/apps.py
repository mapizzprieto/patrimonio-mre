from django.apps import AppConfig


class InventarioConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "inventario"
    verbose_name = "Patrimônio"

    def ready(self):
        from . import busca  # noqa: F401  (registra a busca sem acentos)
