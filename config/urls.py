from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Patrimônio do MRE – administração (CPAT)"
admin.site.site_title = "Patrimônio – administração"
admin.site.index_title = "Administração"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("inventario.urls")),
]
