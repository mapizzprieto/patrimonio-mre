from django.contrib.auth import views as auth_views
from django.urls import path

from . import views as v
from . import views_contabilidade as vct
from . import views_verificacao as vv
from . import views_acesso as va
from . import views_unidades as vu
from . import views_campanha as vc
from . import views_importacao as vi

urlpatterns = [
    path("manual/", v.manual, name="manual"),
    path("posto/<int:pk>/contabilidade/", vct.contabilidade_posto, name="contabilidade_posto"),
    path("contabilidade/efny/", vct.contabilidade_efny, name="contabilidade_efny"),
    path("contabilidade/itens/", vct.contabilidade_itens, name="contabilidade_itens"),
    path("", v.inicio, name="inicio"),
    path("entrar/", auth_views.LoginView.as_view(template_name="inventario/login.html"), name="login"),
    path("sair/", auth_views.LogoutView.as_view(), name="logout"),
    path("cadastro/", va.cadastro, name="cadastro"),
    path("solicitar-acesso/", va.solicitar_acesso, name="solicitar_acesso"),
    path("solicitacoes/", va.solicitacoes, name="solicitacoes"),
    path("solicitacoes/<int:pk>/decidir/", va.decidir, name="decidir_solicitacao"),
    path("importar-planilha/", vi.importar_planilha, name="importar_planilha"),
    path("inventario/<int:pk>/importacao/", vi.relatorio_importacao, name="relatorio_importacao"),
    path("inventario/<int:pk>/liberar/", vi.liberar_inventario, name="liberar_inventario"),
    path("inventario/<int:pk>/apagar/", vi.apagar_inventario, name="apagar_inventario"),
    path("posto/<int:pk>/", v.posto, name="posto"),
    path("inventario/<int:pk>/", v.inventario, name="inventario"),
    path("inventario/<int:pk>/incorporar/", v.incorporar, name="incorporar"),
    path("inventario/<int:pk>/incorporar-lote/", v.incorporar_lote, name="incorporar_lote"),
    path("inventario/<int:pk>/receber-transferencia/", v.receber_transferencia, name="receber_transferencia"),
    path("inventario/<int:pk>/baixar-numeros/", v.baixar_numeros, name="baixar_numeros"),
    path("inventario/<int:pk>/baixar-selecionados/", v.baixar_selecionados, name="baixar_selecionados"),
    path("inventario/<int:pk>/registrar-vago/", v.registrar_vago, name="registrar_vago"),
    path("bem/<int:pk>/", v.ficha, name="ficha"),
    path("bem/<int:pk>/baixar/", v.baixar, name="baixar"),
    path("bem/<int:pk>/baixa-parcial/", v.baixa_parcial, name="baixa_parcial"),
    path("bem/<int:pk>/eliminar/", v.eliminar_registro, name="eliminar_registro"),
    path("bem/<int:pk>/enviar/", v.enviar_para_posto, name="enviar_para_posto"),
    path("transito/<int:pk>/cancelar/", v.cancelar_transito, name="cancelar_transito"),
    path("transito/<int:pk>/receber/", v.receber_transito, name="receber_transito"),
    path("bem/<int:pk>/reincorporar/", v.reincorporar, name="reincorporar"),
    path("bem/<int:pk>/editar/", v.editar, name="editar"),
    path("inventario/<int:pk>/locais/", v.locais, name="locais"),
    path("inventario/<int:pk>/problemas/", v.problemas, name="problemas"),
    path("inventario/<int:pk>/unidades/", vu.unidades, name="unidades"),
    path("inventario/<int:pk>/inventario-anual/", vc.campanhas, name="campanhas"),
    path("inventario-anual/<int:campanha>/unidade/<int:unidade>/iniciar/", vc.iniciar, name="iniciar_relatorio"),
    path("inventario-anual/<int:pk>/compliance/", vc.compliance, name="compliance"),
    path("relatorio-unidade/<int:pk>/", vc.relatorio, name="relatorio_unidade"),
    path("relatorio-unidade/<int:pk>/coleta/", vc.coleta, name="coleta_unidade"),
    path("relatorio-unidade/<int:pk>/enviar/", vc.enviar, name="enviar_relatorio"),
    path("relatorio-unidade/<int:pk>/api/", vc.api_coleta, name="api_coleta_unidade"),
    path("relatorio-unidade/<int:pk>/processar/", vc.processar, name="processar_relatorio"),
    path("inventario/<int:pk>/verificacoes/", vv.verificacoes, name="verificacoes"),
    path("verificacao/<int:pk>/", vv.verificacao, name="verificacao"),
    path("verificacao/<int:pk>/coleta/", vv.coleta, name="coleta"),
    path("verificacao/<int:pk>/acao/", vv.acao_lista, name="verificacao_acao"),
    path("verificacao/<int:pk>/encerrar/", vv.encerrar, name="verificacao_encerrar"),
    path("verificacao/<int:pk>/aplicar/", vv.aplicar, name="verificacao_aplicar"),
    path("verificacao/<int:pk>/relatorio.pdf", vv.relatorio_pdf, name="verificacao_relatorio"),
    path("api/verificacao/<int:pk>/leitura/", vv.api_leitura, name="api_leitura"),
    path("api/verificacao/<int:pk>/sem-etiqueta/", vv.api_sem_etiqueta, name="api_sem_etiqueta"),
    path("api/leitura/<int:pk>/acao/", vv.api_acao, name="api_acao"),
]
