import time
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from . import services as s
from .models import Conta, FuncaoPosto, Inventario, Numero, Posto, Vinculo

F, M = Vinculo.Forma, Vinculo.Motivo


class Base(TestCase):
    def setUp(self):
        self.conta = Conta.objects.create(codigo="123110303", descricao="MOBILIARIO EM GERAL", grupo_antigo=42)
        self.seul = Inventario.objects.create(posto=Posto.objects.create(nome="E Seul"), nome="Chancelaria", moeda="USD")
        self.londres = Inventario.objects.create(posto=Posto.objects.create(nome="CG Londres"), nome="Chancelaria", moeda="GBP")

    def novo(self, inv=None, data=date(2024, 1, 10), **kw):
        return s.incorporar(inventario=inv or self.seul, conta=self.conta, data=data, expediente="MM 1",
                            forma=F.COMPRA, descricao=kw.pop("descricao", "Laminadora"), valor_inicial=Decimal("100"), **kw)


class NumeracaoTests(Base):
    def test_numeros_sequenciais_por_inventario(self):
        a, b = self.novo(), self.novo()
        c = self.novo(self.londres)
        self.assertEqual((a.numero.numero, b.numero.numero, c.numero.numero), (1, 2, 1))

    def test_vago_conta_para_proximo_numero_e_pode_ser_usado(self):
        self.novo()
        vago = s.registrar_vago(inventario=self.seul, observacao="plaqueta pulada")
        self.assertEqual(vago.numero, 2)
        self.assertEqual(self.novo().numero.numero, 3)
        v = self.novo(numero_vago=vago)
        self.assertEqual(v.numero.numero, 2)
        with self.assertRaises(ValidationError):
            self.novo(numero_vago=Numero.objects.get(pk=vago.pk))  # já não está vago

    def test_expediente_obrigatorio(self):
        with self.assertRaises(ValidationError):
            s.incorporar(inventario=self.seul, conta=self.conta, data=date(2024, 1, 1), expediente="  ",
                         forma=F.COMPRA, descricao="x")
        v = self.novo()
        with self.assertRaises(ValidationError):
            s.baixar(vinculo=v, data=date(2024, 2, 1), expediente="")
        with self.assertRaises(ValidationError):
            s.baixar_lote(vinculos=[v], data=date(2024, 2, 1), expediente="")
        with self.assertRaises(ValidationError):
            s.transferir(vinculo_origem=v, inventario_destino=self.londres, data=date(2024, 5, 2),
                         expediente="", valor_inicial=1)
        self.assertIsNone(Vinculo.objects.get(pk=v.pk).data_baixa)

    def test_numero_usado_nao_e_reatribuido(self):
        v = self.novo()
        outro = self.novo()
        n = Numero.objects.get(pk=v.numero.pk)
        n.bem = outro.bem
        with self.assertRaises(ValidationError):
            n.full_clean()

    def test_numero_duplicado_barrado_no_banco(self):
        self.novo()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Numero.objects.create(inventario=self.seul, numero=1)


class TransferenciaTests(Base):
    def test_transferencia_fecha_origem_mesma_data_e_expediente(self):
        origem = self.novo()
        novo = s.transferir(vinculo_origem=origem, inventario_destino=self.londres, data=date(2024, 5, 2),
                            expediente="MM 50", valor_inicial=Decimal("80"))
        origem.refresh_from_db()
        self.assertEqual((origem.data_baixa, origem.expediente_baixa, origem.motivo_baixa),
                         (date(2024, 5, 2), "MM 50", M.TRANSFERENCIA))
        self.assertEqual(novo.bem_id, origem.bem_id)
        self.assertEqual(novo.numero.inventario, self.londres)
        self.assertEqual(novo.bem.primeira_incorporacao, date(2024, 1, 10))
        self.assertEqual(novo.descricao, "Laminadora")

    def test_transferencia_de_bem_baixado_falha_e_nada_grava(self):
        origem = self.novo()
        s.baixar(vinculo=origem, data=date(2024, 2, 1), expediente="MM 2")
        with self.assertRaises(ValidationError):
            s.transferir(vinculo_origem=origem, inventario_destino=self.londres, data=date(2024, 5, 2),
                         expediente="MM 50", valor_inicial=1)
        self.assertFalse(self.londres.numeros.exists())

    def test_um_vinculo_ativo_por_bem_no_banco(self):
        v = self.novo()
        n2 = Numero.objects.create(inventario=self.londres, numero=1, bem=v.bem)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Vinculo.objects.create(bem=v.bem, numero=n2, forma_incorporacao=F.OUTRA,
                                   data_incorporacao=date(2024, 3, 1), descricao="x")


class ReincorporacaoTests(Base):
    def test_reincorporacao_cria_vinculo_novo_no_mesmo_numero(self):
        v = self.novo()
        s.baixar(vinculo=v, data=date(2024, 3, 1), expediente="MM 3")
        r = s.reincorporar(vinculo_baixado=v, data=date(2024, 8, 1), expediente="MM 8")
        self.assertEqual((r.numero_id, r.bem_id, r.forma_incorporacao), (v.numero_id, v.bem_id, F.REINCORPORACAO))
        v.refresh_from_db()
        self.assertEqual(v.data_baixa, date(2024, 3, 1))  # a baixa original permanece registrada
        self.assertEqual(r.bem.vinculos.count(), 2)

    def test_nao_reincorpora_bem_transferido(self):
        v = self.novo()
        s.transferir(vinculo_origem=v, inventario_destino=self.londres, data=date(2024, 5, 2),
                     expediente="MM 50", valor_inicial=1)
        with self.assertRaises(ValidationError):
            s.reincorporar(vinculo_baixado=v, data=date(2024, 8, 1), expediente="MM 8")


class LoteTests(Base):
    def test_incorporacao_em_lote_1000(self):
        self.novo()
        t = time.perf_counter()
        lote = s.incorporar_lote(inventario=self.seul, conta=self.conta, data=date(2025, 1, 5), expediente="MM 900",
                                 forma=F.COMPRA, quantidade=1000, descricao="Computador modelo X",
                                 valor_inicial=Decimal("750"))
        dt = time.perf_counter() - t
        self.assertEqual(len(lote), 1000)
        self.assertEqual([lote[0].numero.numero, lote[-1].numero.numero], [2, 1001])
        self.assertEqual(Vinculo.objects.filter(expediente_incorporacao="MM 900").count(), 1000)
        self.assertEqual(Vinculo.history.filter(expediente_incorporacao="MM 900").count(), 1000)
        print(f"\n  incorporação de 1.000 bens: {dt:.2f}s")

    def test_lote_com_itens_variaveis(self):
        lote = s.incorporar_lote(inventario=self.seul, conta=self.conta, data=date(2025, 1, 5), expediente="MM 9",
                                 forma=F.COMPRA, descricao="Notebook", valor_inicial=Decimal("900"),
                                 itens=[{"descricao": f"Notebook, série {i}"} for i in range(3)])
        self.assertEqual([v.descricao for v in lote], ["Notebook, série 0", "Notebook, série 1", "Notebook, série 2"])

    def test_lote_invalido_nao_grava_nada(self):
        with self.assertRaises(ValidationError):
            s.incorporar_lote(inventario=self.seul, conta=self.conta, data=date(2025, 1, 5), expediente="MM 9",
                              forma=F.COMPRA, itens=[{"descricao": "ok"}, {"descricao": ""}])
        self.assertFalse(self.seul.numeros.exists())

    def test_baixa_em_lote_1000(self):
        lote = s.incorporar_lote(inventario=self.seul, conta=self.conta, data=date(2020, 1, 5), expediente="MM 1",
                                 forma=F.COMPRA, quantidade=1000, descricao="Computador antigo")
        t = time.perf_counter()
        s.baixar_lote(vinculos=Vinculo.objects.filter(expediente_incorporacao="MM 1"), data=date(2025, 6, 1),
                      expediente="MM 700", observacoes="Doados à prefeitura")
        dt = time.perf_counter() - t
        self.assertEqual(Vinculo.objects.filter(data_baixa=date(2025, 6, 1), expediente_baixa="MM 700").count(), 1000)
        print(f"\n  baixa de 1.000 bens: {dt:.2f}s")

    def test_baixa_em_lote_tudo_ou_nada(self):
        lote = s.incorporar_lote(inventario=self.seul, conta=self.conta, data=date(2020, 1, 5), expediente="MM 1",
                                 forma=F.COMPRA, quantidade=3, descricao="PC")
        s.baixar(vinculo=lote[1], data=date(2021, 1, 1), expediente="MM 2")
        with self.assertRaises(ValidationError):
            s.baixar_lote(vinculos=lote, data=date(2025, 6, 1), expediente="MM 700")
        self.assertEqual(Vinculo.objects.filter(expediente_baixa="MM 700").count(), 0)


class TelasUsuarioTests(Base):
    """Interface dos postos e da CPAT."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario
        self.op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=self.op, tipo="operador").postos.set([self.londres.posto])
        self.cpat = User.objects.create_user("cp", password="x")
        PerfilUsuario.objects.create(usuario=self.cpat, tipo="cpat")
        self.client.force_login(self.op)

    def get(self, nome, *args, **q):
        from django.urls import reverse
        return self.client.get(reverse(nome, args=args), q)

    def post(self, nome, *args, **dados):
        from django.urls import reverse
        return self.client.post(reverse(nome, args=args), dados)

    def test_login_obrigatorio(self):
        self.client.logout()
        r = self.get("inicio")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar/", r["Location"])

    def test_todos_consultam_tudo_mas_so_alteram_o_seu(self):
        r = self.get("inicio")
        self.assertContains(r, "Meus postos")
        self.assertContains(r, "E Seul")
        v_seul = self.novo()
        self.assertEqual(self.get("inventario", self.seul.pk).status_code, 200)
        self.assertEqual(self.get("ficha", v_seul.pk).status_code, 200)
        self.assertEqual(self.get("posto", self.seul.posto.pk).status_code, 200)
        self.assertNotContains(self.get("inventario", self.seul.pk), "Incorporar bem")
        self.assertNotContains(self.get("ficha", v_seul.pk), "Baixar")
        for nome, pk in [("incorporar", self.seul.pk), ("incorporar_lote", self.seul.pk), ("baixar_numeros", self.seul.pk),
                         ("receber_transferencia", self.seul.pk), ("registrar_vago", self.seul.pk),
                         ("baixar", v_seul.pk), ("editar", v_seul.pk)]:
            self.assertEqual(self.get(nome, pk).status_code, 403, nome)
        self.assertEqual(self.post("baixar_selecionados", self.seul.pk, sel=v_seul.pk).status_code, 403)
        self.assertContains(self.get("inventario", self.londres.pk), "Incorporar bem")

    def test_paginas_abrem(self):
        v = self.novo(self.londres)
        for nome, args in [("posto", [self.londres.posto.pk]), ("inventario", [self.londres.pk]),
                           ("ficha", [v.pk]), ("incorporar", [self.londres.pk]), ("incorporar_lote", [self.londres.pk]),
                           ("receber_transferencia", [self.londres.pk]), ("baixar_numeros", [self.londres.pk]),
                           ("registrar_vago", [self.londres.pk]), ("baixar", [v.pk]), ("editar", [v.pk])]:
            self.assertEqual(self.get(nome, *args).status_code, 200, nome)

    def test_lista_filtra_e_busca(self):
        self.novo(self.londres, descricao="Mesa de reunião")
        b = self.novo(self.londres, descricao="Cadeira giratória")
        s.baixar(vinculo=b, data=date(2024, 2, 1), expediente="MM 2")
        r = self.get("inventario", self.londres.pk)
        self.assertContains(r, "Mesa de reunião")
        self.assertNotContains(r, "Cadeira giratória")
        r = self.get("inventario", self.londres.pk, situacao="baixado")
        self.assertContains(r, "Cadeira giratória")
        r = self.get("inventario", self.londres.pk, situacao="todos", q="reunião")
        self.assertContains(r, "Mesa de reunião")
        self.assertNotContains(r, "Cadeira giratória")

    def test_operador_recebe_transferencia_de_outro_posto(self):
        o = self.novo()  # em E Seul, posto que o operador não vê
        base = {"inventario_origem": self.seul.pk, "numero_origem": 1, "data": "2025-03-01", "expediente": "MM 10",
                "valor_inicial": "", "estado": "", "localizacao": "", "responsavel": "", "observacoes": "",
                "descricao": ""}
        r = self.post("receber_transferencia", self.londres.pk, **base)
        self.assertContains(r, "USD 100,00")
        r = self.post("receber_transferencia", self.londres.pk, **{**base, "valor_inicial": "80", "confirmar": "1"})
        self.assertEqual(r.status_code, 302)
        o.refresh_from_db()
        self.assertEqual(o.motivo_baixa, M.TRANSFERENCIA)

    def test_baixar_marcados_e_todos_do_filtro(self):
        lote = s.incorporar_lote(inventario=self.londres, conta=self.conta, data=date(2020, 1, 1), expediente="MM 1",
                                 forma=F.COMPRA, quantidade=8, descricao="PC antigo")
        s.incorporar_lote(inventario=self.londres, conta=self.conta, data=date(2020, 1, 1), expediente="MM 1",
                          forma=F.COMPRA, quantidade=2, descricao="Mesa")
        from django.urls import reverse
        url = reverse("baixar_selecionados", args=[self.londres.pk])
        r = self.client.post(url, {"sel": [lote[0].pk, lote[1].pk]})
        self.assertContains(r, "Baixar 2 bens")
        self.client.post(url, {"sel": [lote[0].pk, lote[1].pk], "aplicar": "1", "data": "2025-01-10",
                               "expediente": "MM 50", "observacoes": ""})
        self.assertEqual(Vinculo.objects.filter(expediente_baixa="MM 50").count(), 2)
        r = self.client.post(url, {"todos_do_filtro": "1", "filtros": "situacao=ativo&q=PC"})
        self.assertContains(r, "Baixar 6 bens")
        self.client.post(url, {"todos_do_filtro": "1", "filtros": "situacao=ativo&q=PC", "aplicar": "1",
                               "data": "2025-01-11", "expediente": "MM 51", "observacoes": ""})
        self.assertEqual(Vinculo.objects.filter(expediente_baixa="MM 51").count(), 6)
        self.assertEqual(Vinculo.objects.filter(descricao="Mesa", data_baixa__isnull=True).count(), 2)

    def test_edicao_conta_so_cpat_e_historico(self):
        v = self.novo(self.londres)
        r = self.get("editar", v.pk)
        self.assertNotContains(r, 'name="conta"')
        dados = {"descricao": "Laminadora nova", "estado": "regular", "valor_inicial": "100", "localizacao": "Sala 3",
                 "responsavel": "", "observacoes": "", "data_incorporacao": "2024-01-10", "expediente_incorporacao": "MM 1"}
        self.assertEqual(self.post("editar", v.pk, **dados).status_code, 302)
        ficha = self.get("ficha", v.pk)
        self.assertContains(ficha, "Sala 3")
        self.assertContains(ficha, "localizacao")  # histórico mostra o campo alterado
        self.client.force_login(self.cpat)
        self.assertContains(self.get("editar", v.pk), 'name="conta"')

    def test_busca_em_todos_os_postos(self):
        self.novo(self.londres, descricao="Piano de cauda")
        r = self.get("inicio", q="piano")
        self.assertContains(r, "Piano de cauda")
        self.client.force_login(self.cpat)
        self.assertContains(self.get("inventario", self.seul.pk), "Incorporar bem")


class VerificacaoTests(Base):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from . import verificacao as vf
        self.vf = vf
        self.u = User.objects.create_user("u")
        self.res = Inventario.objects.create(posto=self.londres.posto, nome="Residência", moeda="GBP", residencia=True)
        self.mesa = self.novo(self.londres, descricao="Mesa de madeira bege 60x90")       # nº 1
        self.cadeira = self.novo(self.londres, descricao="Cadeira giratória preta")      # nº 2
        self.armario = self.novo(self.londres, descricao="Armário de aço cinza")         # nº 3
        self.velho = self.novo(self.londres, descricao="Fax antigo")                     # nº 4
        s.baixar(vinculo=self.velho, data=date(2024, 6, 1), expediente="MM 9")
        s.registrar_vago(inventario=self.londres, observacao="pulado")                   # nº 5 vago
        self.verif = vf.abrir(inventario=self.londres, usuario=self.u)
        self.sala = vf.obter_local(inventario=self.londres, predio="Anexo I", andar="6º andar", sala="629")
        self.sala2 = vf.obter_local(inventario=self.londres, predio="Anexo I", andar="6º andar", sala="630")

    def ler(self, n, local=None, **kw):
        return self.vf.registrar_leitura(verificacao=self.verif, local=local or self.sala, numero=n, usuario=self.u, **kw)

    def test_uma_verificacao_aberta_por_inventario(self):
        with self.assertRaises(ValidationError):
            self.vf.abrir(inventario=self.londres, usuario=self.u)

    def test_classificacao_e_listas_basicas(self):
        self.assertEqual(self.ler(1)[0], "ok")
        self.assertEqual(self.ler(4)[1].resultado, "baixado")
        self.assertEqual(self.ler(5)[1].resultado, "vago")
        self.assertEqual(self.ler(999)[1].resultado, "inexistente")
        ls = self.vf.listas(self.verif)
        self.assertEqual([l.numero for l in ls[1]], [1])
        self.assertEqual([l.numero for l in ls[2]], [4])
        self.assertEqual([v.numero.numero for v in ls[3]], [2, 3])
        self.assertEqual(sorted(l.numero for l in ls[7]), [5, 999])

    def test_releitura_pergunta_e_decide(self):
        self.ler(1)
        sit, anterior = self.ler(1, local=self.sala2)
        self.assertEqual(sit, "ja_lido")
        self.assertEqual(anterior.local, self.sala)
        self.assertEqual(self.ler(1, local=self.sala2, decisao="mesmo")[0], "atualizado")
        self.assertEqual(self.verif.leituras.get(numero=1).local, self.sala2)
        sit, dup = self.ler(1, decisao="outro")
        self.assertEqual(sit, "duplicata")
        ls = self.vf.listas(self.verif)
        self.assertEqual(ls[5].count(), 1)
        se = self.vf.separar_duplicata(dup, descricao="Mesa igual, sem etiqueta", usuario=self.u)
        self.assertEqual(list(self.vf.listas(self.verif)[4]), [se])

    def test_nao_confere_fica_em_analise_ate_resolver(self):
        _, l = self.ler(2)
        self.vf.marcar_nao_confere(l, "Na verdade é uma mesa")
        ls = self.vf.listas(self.verif)
        self.assertEqual(list(ls[6]), [l])
        self.assertNotIn(self.cadeira.pk, [v.pk for v in ls[3]])
        self.assertNotIn(l, ls[1])
        self.vf.resolver_nao_confere(l, e_o_bem=False, nota="etiqueta trocada")
        self.assertIn(self.cadeira.pk, [v.pk for v in self.vf.listas(self.verif)[3]])
        self.vf.resolver_nao_confere(l, e_o_bem=True)
        self.assertIn(l, self.vf.listas(self.verif)[1])

    def test_outro_inventario_marcado_pelo_operador(self):
        _, l = self.ler(3)
        self.vf.marcar_outro_inventario(l, self.res)
        ls = self.vf.listas(self.verif)
        self.assertEqual(list(ls[7]), [l])
        self.assertIn(self.armario.pk, [v.pk for v in ls[3]])

    def test_cruzamento_sem_etiqueta_com_nao_encontrado(self):
        self.ler(1)
        se = self.vf.registrar_sem_etiqueta(verificacao=self.verif, local=self.sala, usuario=self.u,
                                            descricao="cadeira preta giratória, sem plaqueta")
        ls = self.vf.listas(self.verif)
        self.assertEqual(self.vf.sugestoes(se, ls[3])[0].pk, self.cadeira.pk)
        self.vf.identificar(se, self.cadeira)
        ls = self.vf.listas(self.verif)
        self.assertEqual([v.numero.numero for v in ls[3]], [3])
        with self.assertRaises(ValidationError):  # bem encontrado não pode ser identificado
            se2 = self.vf.registrar_sem_etiqueta(verificacao=self.verif, local=self.sala, usuario=self.u, descricao="x")
            self.vf.identificar(se2, self.mesa)

    def test_encerrar_relatorio_e_aplicar(self):
        from django.contrib.auth.models import User
        FuncaoPosto.objects.create(posto=self.londres.posto, funcao="chefe", nome="Cônsul Fulano", inicio=date(2020, 1, 1))
        self.ler(1, estado="regular")
        self.ler(2, local=self.sala2)
        with self.assertRaises(ValidationError):
            self.vf.aplicar_resultados(self.verif, self.u)
        self.vf.encerrar(self.verif, self.u)
        r = self.verif.relatorio
        self.assertEqual([x["numero"] for x in r["listas"]["3"]], [3])
        self.assertEqual([s_["funcao"] for s_ in r["signatarios"]],
                         ["Chefe do posto", "Chefe da administração", "Gestor patrimonial"])
        self.assertEqual(r["signatarios"][0]["nome"], "Cônsul Fulano")
        with self.assertRaises(ValidationError):
            self.ler(3)
        self.assertEqual(self.vf.aplicar_resultados(self.verif, self.u), 2)
        self.mesa.refresh_from_db()
        self.assertEqual((self.mesa.local, self.mesa.estado), (self.sala, "regular"))
        self.assertEqual(Vinculo.objects.get(pk=self.cadeira.pk).local, self.sala2)
        with self.assertRaises(ValidationError):
            self.vf.aplicar_resultados(self.verif, self.u)

    def test_residencia_so_chefe_assina(self):
        self.assertEqual([x["funcao"] for x in self.vf.signatarios(self.res)], ["Chefe do posto"])


class TelasVerificacaoTests(Base):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario
        self.op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=self.op, tipo="operador").postos.set([self.londres.posto])
        self.outro = User.objects.create_user("outro", password="x")
        PerfilUsuario.objects.create(usuario=self.outro, tipo="operador").postos.set([self.seul.posto])
        self.client.force_login(self.op)
        self.mesa = self.novo(self.londres, descricao="Mesa de madeira")
        self.cad = self.novo(self.londres, descricao="Cadeira preta")

    def url(self, nome, *a):
        from django.urls import reverse
        return reverse(nome, args=a)

    def test_fluxo_completo_pelas_telas(self):
        r = self.client.post(self.url("verificacoes", self.londres.pk), {"observacoes": "anual"})
        verif = self.londres.verificacoes.get()
        self.assertRedirects(r, self.url("verificacao", verif.pk))
        r = self.client.post(self.url("coleta", verif.pk), {"predio": "Anexo I", "andar": "6º", "sala": "629"})
        local = self.londres.locais.get()
        self.assertRedirects(r, self.url("coleta", verif.pk) + f"?local={local.pk}")
        self.assertContains(self.client.get(r["Location"]), "Registrar")
        api = self.url("api_leitura", verif.pk)
        j = self.client.post(api, {"numero": "0001", "local": local.pk, "estado": "bom"}).json()
        self.assertEqual((j["situacao"], j["leitura"]["classe"]), ("ok", "ok"))
        j = self.client.post(api, {"numero": "1", "local": local.pk}).json()
        self.assertEqual(j["situacao"], "ja_lido")
        j = self.client.post(api, {"numero": "1", "local": local.pk, "decisao": "mesmo"}).json()
        self.assertEqual(j["situacao"], "atualizado")
        j = self.client.post(api, {"numero": "77", "local": local.pk}).json()
        self.assertIn("outro inventário", j["leitura"]["rotulo"])
        lid = j["leitura"]["id"]
        self.assertEqual(self.client.post(self.url("api_acao", lid), {"acao": "desfazer"}).json(), {"removida": lid})
        j = self.client.post(self.url("api_sem_etiqueta", verif.pk),
                             {"local": local.pk, "descricao": "cadeira preta sem plaqueta"}).json()
        se = verif.sem_etiqueta.get(pk=j["id"])
        r = self.client.get(self.url("verificacao", verif.pk), {"lista": 4})
        self.assertContains(r, "É o nº 2?")
        self.client.post(self.url("verificacao_acao", verif.pk),
                         {"acao": "identificar", "sem": se.pk, "vinculo": self.cad.pk, "lista": 4})
        se.refresh_from_db()
        self.assertEqual(se.vinculo_identificado, self.cad)
        for n in range(1, 8):
            self.assertEqual(self.client.get(self.url("verificacao", verif.pk), {"lista": n}).status_code, 200)
        self.assertContains(self.client.get(self.url("verificacao_encerrar", verif.pk)), "Encerrar e gerar relatório")
        self.client.post(self.url("verificacao_encerrar", verif.pk))
        verif.refresh_from_db()
        self.assertFalse(verif.aberta)
        pdf = self.client.get(self.url("verificacao_relatorio", verif.pk))
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.client.post(self.url("verificacao_aplicar", verif.pk))
        self.mesa.refresh_from_db()
        self.assertEqual((self.mesa.local, self.mesa.estado), (local, "bom"))
        self.assertContains(self.client.get(self.url("ficha", self.mesa.pk)), "Anexo I · 6º · 629")

    def test_quem_nao_opera_so_consulta(self):
        from . import verificacao as vf
        verif = vf.abrir(inventario=self.londres, usuario=self.op)
        local = vf.obter_local(inventario=self.londres, sala="1")
        self.client.force_login(self.outro)
        r = self.client.get(self.url("verificacao", verif.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Coletar")
        self.assertEqual(self.client.get(self.url("coleta", verif.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url("api_leitura", verif.pk), {"numero": "1", "local": local.pk}).status_code, 403)
        self.assertEqual(self.client.post(self.url("verificacoes", self.londres.pk)).status_code, 403)


class LocaisTests(Base):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario
        self.op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=self.op, tipo="operador").postos.set([self.londres.posto])
        self.client.force_login(self.op)
        self.a = self.novo(self.londres, descricao="Mesa A", localizacao="4º ANDAR, ESTOQUE")
        self.b = self.novo(self.londres, descricao="Mesa B", localizacao="4º ANDAR, ESTOQUE")
        self.c = self.novo(self.londres, descricao="Lençol", localizacao="BENS BAIXADOS")
        self.d = self.novo(self.londres, descricao="Cofre", localizacao="COFRE")

    def url(self, nome, *a):
        from django.urls import reverse
        return reverse(nome, args=a)

    def test_ordem_padrao_decrescente(self):
        html = self.client.get(self.url("inventario", self.londres.pk)).content.decode()
        self.assertLess(html.index("Cofre"), html.index("Mesa A"))
        html = self.client.get(self.url("inventario", self.londres.pk), {"ordem": "crescente"}).content.decode()
        self.assertLess(html.index("Mesa A"), html.index("Cofre"))

    def test_sugestao(self):
        from .locais import sugerir
        self.assertEqual(sugerir("4º ANDAR, ESTOQUE"), {"predio": "", "andar": "4º andar", "sala": "Estoque"})
        self.assertEqual(sugerir("COFRE")["sala"], "Cofre")
        self.assertEqual(sugerir("S01"), {"predio": "", "andar": "Subsolo", "sala": "S01"})
        self.assertEqual(sugerir("T04"), {"predio": "", "andar": "Térreo", "sala": "T04"})
        self.assertEqual(sugerir("404"), {"predio": "", "andar": "4º andar", "sala": "404"})
        self.assertEqual(sugerir("2024")["sala"], "2024")  # 4 dígitos: não é código de sala

    def test_depara_salvar_e_aplicar(self):
        url = self.url("locais", self.londres.pk)
        r = self.client.get(url + "?aba=depara")
        self.assertContains(r, "4º ANDAR, ESTOQUE")
        textos = [t.decode() for t in []]
        page = r.content.decode()
        linhas = {}
        import re
        for i, t in re.findall(r'name="texto_(\d+)" value="([^"]+)"', page):
            linhas[t.replace("&#x27;", "'")] = i
        dados = {"acao": "salvar_depara", "linhas": len(linhas)}
        for t, i in linhas.items():
            dados[f"texto_{i}"] = t
        i = linhas["4º ANDAR, ESTOQUE"]; dados.update({f"escolha_{i}": "novo", f"andar_{i}": "4º andar", f"sala_{i}": "Estoque"})
        i = linhas["BENS BAIXADOS"]; dados[f"escolha_{i}"] = "ignorar"
        self.client.post(url, dados)
        estoque = self.londres.locais.get(sala="Estoque")
        self.assertEqual(self.londres.mapeamentos.count(), 2)
        self.a.refresh_from_db()
        self.assertIsNone(self.a.local)  # salvar não altera bens
        # bem que já tem local não é sobrescrito
        outro = self.londres.locais.create(sala="Sala 1")
        Vinculo.objects.filter(pk=self.b.pk).update(local=outro)
        self.client.post(url, {"acao": "aplicar"})
        self.assertEqual(Vinculo.objects.get(pk=self.a.pk).local, estoque)
        self.assertEqual(Vinculo.objects.get(pk=self.b.pk).local, outro)
        self.assertIsNone(Vinculo.objects.get(pk=self.c.pk).local)
        # local em uso não pode ser excluído
        self.client.post(url, {"acao": "excluir_local", "id": estoque.pk})
        self.assertTrue(self.londres.locais.filter(pk=estoque.pk).exists())

    def test_cadastro_e_edicao_de_local_sem_verificacao(self):
        url = self.url("locais", self.londres.pk)
        self.client.post(url, {"acao": "novo_local", "predio": "Anexo I", "andar": "6º andar", "sala": "629"})
        l = self.londres.locais.get()
        self.client.post(url, {"acao": "editar_local", "id": l.pk, "predio": "Anexo I", "andar": "6º andar", "sala": "Sala 629"})
        l.refresh_from_db()
        self.assertEqual(str(l), "Anexo I · 6º andar · Sala 629")
        self.client.post(url, {"acao": "excluir_local", "id": l.pk})
        self.assertFalse(self.londres.locais.exists())

    def test_quem_nao_opera_so_ve(self):
        self.client.force_login(self.op)
        self.assertEqual(self.client.get(self.url("locais", self.seul.pk)).status_code, 200)
        self.assertEqual(self.client.post(self.url("locais", self.seul.pk), {"acao": "novo_local", "sala": "x"}).status_code, 403)


class VerificacaoParcialTests(Base):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario, Verificacao
        from . import verificacao as vf
        self.vf, self.Ver = vf, Verificacao
        self.op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=self.op, tipo="operador").postos.set([self.londres.posto])
        self.mesa = self.novo(self.londres, descricao="Mesa", estado="bom")
        self.cad = self.novo(self.londres, descricao="Cadeira")
        self.sala = vf.obter_local(inventario=self.londres, andar="2º andar", sala="Sala 4")
        self.p = vf.abrir(inventario=self.londres, usuario=self.op, tipo=Verificacao.Tipo.PARCIAL)

    def test_varias_parciais_e_um_completo(self):
        self.vf.abrir(inventario=self.londres, usuario=self.op, tipo=self.Ver.Tipo.PARCIAL)
        self.vf.abrir(inventario=self.londres, usuario=self.op)
        with self.assertRaises(ValidationError):
            self.vf.abrir(inventario=self.londres, usuario=self.op)

    def test_corrige_na_hora_e_desfaz(self):
        _, l = self.vf.registrar_leitura(verificacao=self.p, local=self.sala, numero=1, usuario=self.op,
                                         estado="regular", responsavel="Fulano")
        self.mesa.refresh_from_db()
        self.assertEqual((self.mesa.local, self.mesa.estado, self.mesa.responsavel), (self.sala, "regular", "Fulano"))
        self.assertEqual(set(l.alteracoes), {"local_id", "estado", "responsavel"})
        self.assertIn("Verificação parcial", self.mesa.history.first().history_change_reason)
        self.vf.desfazer_leitura(l)
        self.mesa.refresh_from_db()
        self.assertEqual((self.mesa.local, self.mesa.estado, self.mesa.responsavel), (None, "bom", ""))

    def test_sem_local_nao_mexe_no_local_e_nao_confere_reverte(self):
        Vinculo.objects.filter(pk=self.cad.pk).update(local=self.sala)
        _, l = self.vf.registrar_leitura(verificacao=self.p, local=None, numero=2, usuario=self.op, estado="pessimo")
        self.cad.refresh_from_db()
        self.assertEqual((self.cad.local, self.cad.estado), (self.sala, "pessimo"))
        self.vf.marcar_nao_confere(l, "é uma mesa")
        self.cad.refresh_from_db()
        self.assertEqual(self.cad.estado, "")

    def test_ocorrencias_sem_nao_encontrados_nem_relatorio(self):
        self.vf.registrar_leitura(verificacao=self.p, local=None, numero=99, usuario=self.op)
        ls = self.vf.listas(self.p)
        self.assertEqual(list(ls[3]), [])
        self.assertEqual([l.numero for l in ls[7]], [99])
        self.assertNotIn(3, self.vf.contagens(ls, parcial=True))
        self.vf.encerrar(self.p, self.op)
        self.assertIsNone(self.p.relatorio)
        with self.assertRaises(ValidationError):
            self.vf.aplicar_resultados(self.p, self.op)

    def test_identificacao_sem_etiqueta_na_parcial(self):
        se = self.vf.registrar_sem_etiqueta(verificacao=self.p, local=None, descricao="cadeira sem plaqueta", usuario=self.op)
        self.vf.identificar(se, self.cad)
        self.vf.registrar_leitura(verificacao=self.p, local=None, numero=1, usuario=self.op)
        se2 = self.vf.registrar_sem_etiqueta(verificacao=self.p, local=None, descricao="mesa", usuario=self.op)
        with self.assertRaises(ValidationError):  # a mesa foi lida
            self.vf.identificar(se2, self.mesa)

    def test_telas(self):
        from django.urls import reverse
        self.client.force_login(self.op)
        r = self.client.post(reverse("verificacoes", args=[self.londres.pk]), {"tipo": "parcial"})
        nova = self.londres.verificacoes.filter(tipo="parcial").latest("pk")
        self.assertRedirects(r, reverse("coleta", args=[nova.pk]))
        self.assertContains(self.client.get(reverse("coleta", args=[nova.pk])), "Responsável")
        j = self.client.post(reverse("api_leitura", args=[nova.pk]), {"numero": "1", "local": "", "estado": "regular",
                                                                     "responsavel": "Beltrano"}).json()
        self.assertIn("Beltrano", j["leitura"]["alteracoes"])
        for n in (1, 2, 4, 5, 6, 7):
            self.assertEqual(self.client.get(reverse("verificacao", args=[nova.pk]), {"lista": n}).status_code, 200)
        self.assertNotContains(self.client.get(reverse("verificacao", args=[nova.pk])), "Ativos não encontrados")
        self.client.post(reverse("verificacao_encerrar", args=[nova.pk]))
        nova.refresh_from_db()
        self.assertFalse(nova.aberta)


class ProblemasTests(Base):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario
        self.op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=self.op, tipo="operador").postos.set([self.londres.posto])
        self.client.force_login(self.op)

    def test_numeros_atipicos(self):
        from .problemas import numeros_atipicos
        self.assertEqual(numeros_atipicos(list(range(1, 5001)) + [400006, 831413]), [400006, 831413])
        self.assertEqual(numeros_atipicos(list(range(1, 500)) + list(range(600, 700))), [])

    def test_aba_e_filtro(self):
        from django.urls import reverse
        for i in range(5):
            self.novo(self.londres, descricao=f"Mesa {i}")
        insv = self.novo(self.londres, descricao="Cadeira quebrada", estado="inservivel")
        Numero.objects.filter(inventario=self.londres, numero=3).update(numero=30)  # cria buraco 3
        r = self.client.get(reverse("problemas", args=[self.londres.pk]))
        self.assertContains(r, "Bens inservíveis ainda ativos")
        self.assertContains(r, "Buracos na numeração")
        r = self.client.get(reverse("inventario", args=[self.londres.pk]), {"situacao": "todos", "problema": "inserviveis_ativos"})
        self.assertContains(r, "Cadeira quebrada")
        self.assertNotContains(r, "Mesa 0")
        self.client.post(reverse("problemas", args=[self.londres.pk]), {"acao": "registrar_vagos", "inicio": 3, "fim": 3})
        self.assertTrue(Numero.objects.get(inventario=self.londres, numero=3).vago)
        self.assertEqual(self.client.post(reverse("problemas", args=[self.seul.pk]),
                                          {"acao": "registrar_vagos", "inicio": 1, "fim": 1}).status_code, 403)


class AcessoTests(Base):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario
        self.cpat = User.objects.create_user("cpat", password="x")
        PerfilUsuario.objects.create(usuario=self.cpat, tipo="cpat")

    def test_fluxo_cadastro_solicitacao_aprovacao(self):
        from django.urls import reverse
        r = self.client.post(reverse("cadastro"), {"first_name": "Ana", "last_name": "Lima", "email": "ana@itamaraty.gov.br",
                                                   "username": "ana", "password1": "SenhaForte#2026", "password2": "SenhaForte#2026"})
        self.assertRedirects(r, reverse("solicitar_acesso"))
        self.assertContains(self.client.get(reverse("inicio")), "Solicitar perfil de acesso")
        self.assertEqual(self.client.get(reverse("incorporar", args=[self.londres.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("solicitacoes")).status_code, 403)
        self.client.post(reverse("solicitar_acesso"), {"tipo": "operador", "postos": [self.londres.posto.pk], "justificativa": "Gestora do posto"})
        self.assertContains(self.client.get(reverse("solicitar_acesso")), "Solicitação pendente")
        self.client.post(reverse("solicitar_acesso"), {"tipo": "operador", "postos": [self.seul.posto.pk], "justificativa": "x"})
        from .models import SolicitacaoAcesso
        self.assertEqual(SolicitacaoAcesso.objects.count(), 1)
        sol = SolicitacaoAcesso.objects.get()
        self.client.force_login(self.cpat)
        self.assertContains(self.client.get(reverse("solicitacoes")), "Gestora do posto")
        self.client.post(reverse("decidir_solicitacao", args=[sol.pk]), {"decisao": "aprovar"})
        from django.contrib.auth.models import User
        ana = User.objects.get(username="ana")
        self.client.force_login(ana)
        self.assertEqual(self.client.get(reverse("incorporar", args=[self.londres.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("incorporar", args=[self.seul.pk])).status_code, 403)
        # pedido de apoio a outro posto acrescenta, não substitui
        self.client.post(reverse("solicitar_acesso"), {"tipo": "operador", "postos": [self.seul.posto.pk], "justificativa": "apoio"})
        from . import pedidos_acesso as acessos
        acessos.aprovar(SolicitacaoAcesso.objects.get(situacao="pendente"), por=self.cpat)
        self.assertEqual(set(ana.perfil.postos.all()), {self.londres.posto, self.seul.posto})

    def test_recusa_exige_resposta_e_cpat_nao_e_rebaixado(self):
        from django.contrib.auth.models import User
        from . import pedidos_acesso as acessos
        u = User.objects.create_user("bia", password="x")
        sol = acessos.solicitar(usuario=u, tipo="operador", postos=[self.seul.posto], justificativa="x")
        with self.assertRaises(ValidationError):
            acessos.recusar(sol, por=self.cpat, resposta="")
        acessos.recusar(sol, por=self.cpat, resposta="Procure o chefe do posto")
        self.assertFalse(hasattr(User.objects.get(pk=u.pk), "perfil") and User.objects.get(pk=u.pk).perfil.pk)
        s2 = acessos.solicitar(usuario=self.cpat, tipo="operador", postos=[self.seul.posto], justificativa="x")
        acessos.aprovar(s2, por=self.cpat)
        self.cpat.perfil.refresh_from_db()
        self.assertEqual(self.cpat.perfil.tipo, "cpat")


class HierarquiaLocaisTests(Base):
    def test_ordem_dos_andares(self):
        from .locais import ordem_andar
        andares = ["8º andar", "Térreo", "", "2º subsolo", "Subsolo", "10º andar", "Mezanino", "2º andar", "Cobertura"]
        self.assertEqual(sorted(andares, key=ordem_andar),
                         ["", "2º subsolo", "Subsolo", "Térreo", "Mezanino", "2º andar", "8º andar", "10º andar", "Cobertura"])

    def test_renomear_andar_e_conflito(self):
        from .locais import arvore, renomear
        from .models import Local
        inv = self.londres
        for andar, sala in [("6o andar", "614"), ("6o andar", "615"), ("6º andar", "614"), ("Térreo", "1")]:
            Local.objects.create(inventario=inv, predio="Anexo I", andar=andar, sala=sala)
        with self.assertRaises(ValidationError):
            renomear(inv, predio="Anexo I", andar="6o andar", novo="6º andar")
        Local.objects.filter(andar="6º andar").delete()
        self.assertEqual(renomear(inv, predio="Anexo I", andar="6o andar", novo="6º andar"), 2)
        self.assertEqual(renomear(inv, predio="Anexo I", novo="Anexo 1"), 3)
        arv = arvore(inv)
        self.assertEqual([a["andar"] for a in arv[0]["andares"]], ["Térreo", "6º andar"])
        self.assertEqual(arv[0]["predio"], "Anexo 1")


class CampanhaTests(Base):
    """Inventário físico anual por unidade: fluxo, regras de colisão e permissões."""

    def setUp(self):
        super().setUp()
        from datetime import datetime, timezone as tz
        from django.contrib.auth.models import User
        from .models import Local, PerfilUsuario, Unidade
        self.tz = tz
        self.dt = lambda d: datetime(2026, 3, d, 12, 0, tzinfo=tz.utc)
        self.sere = Inventario.objects.create(posto=Posto.objects.create(nome="SERE"), nome="Inventário Geral",
                                              moeda="BRL", usa_unidades=True)
        U = lambda sigla: Unidade.objects.create(inventario=self.sere, sigla=sigla, nome=sigla)
        self.y, self.w, self.cgph, self.cpat_u = U("DY"), U("DW"), U("CGPH"), U("CPAT")
        L = lambda sala, u: Local.objects.create(inventario=self.sere, predio="Anexo I", sala=sala, unidade=u)
        self.x, self.v, self.d = L("X", self.y), L("V", self.w), L("Depósito", self.cgph)
        self.a = self.novo(self.sere, descricao="Cadeira giratória", local=self.x)
        self.b = self.novo(self.sere, descricao="Obra de arte", local=self.x)
        self.t = self.novo(self.sere, descricao="Token criptográfico", local=self.x)
        self.t.responsabilidade_individual = True
        self.t.save()
        self.cpat = User.objects.create_user("cpat", password="x")
        PerfilUsuario.objects.create(usuario=self.cpat, tipo="cpat")
        self.iy = User.objects.create_user("iy", password="x")
        PerfilUsuario.objects.create(usuario=self.iy, tipo="inventariante").unidades.add(self.y)
        self.iw = User.objects.create_user("iw", password="x")
        PerfilUsuario.objects.create(usuario=self.iw, tipo="inventariante").unidades.add(self.w, self.cgph)
        from . import campanha as cp
        self.cp = cp
        self.c = cp.abrir_campanha(self.sere, 2026, por=self.cpat)

    def rel(self, unidade, por):
        return self.cp.iniciar_relatorio(self.c, unidade, por=por)

    def ler(self, rel, sala, vinculo, dia, por, **kw):
        o = self.cp.registrar(rel, sala, vinculo.numero.numero, por=por, **kw)
        o.momento = self.dt(dia)
        o.save()
        return o

    def conferir_e_enviar(self, rel, sala, dia, por):
        self.cp.conferir_sala(rel, sala, por=por)
        rel.salas_conferidas.update(momento=self.dt(dia))
        return self.cp.enviar(rel, por=por, chefe="Chefe", supervisor="Supervisor", declaracao=True)

    def refresh(self, *vs):
        for v in vs:
            v.refresh_from_db()

    def test_carga_padrao_pela_sala(self):
        self.assertEqual(self.a.unidade, self.y)

    def test_cenario_cgph_nao_localizado_e_depois_encontrado(self):
        ry = self.rel(self.y, self.iy)
        self.ler(ry, self.x, self.b, 5, self.iy)
        self.ler(ry, self.x, self.t, 5, self.iy)
        self.assertEqual(self.conferir_e_enviar(ry, self.x, 5, self.iy), 1)  # só a cadeira faltou
        self.cp.processar(ry, por=self.cpat)
        self.refresh(self.a, self.b)
        self.assertEqual(self.a.nao_localizado_desde, date(2026, 3, 5))
        self.assertIsNone(self.b.nao_localizado_desde)
        self.assertEqual(self.b.ultima_observacao_relatorio, ry)
        rc = self.rel(self.cgph, self.iw)
        self.ler(rc, self.d, self.a, 20, self.iw)
        self.conferir_e_enviar(rc, self.d, 20, self.iw)
        self.cp.processar(rc, por=self.cpat)
        self.refresh(self.a)
        self.assertEqual((self.a.local, self.a.unidade, self.a.nao_localizado_desde), (self.d, self.cgph, None))

    def test_ordem_de_processamento_nao_importa(self):
        rw = self.rel(self.w, self.iw)
        self.ler(rw, self.v, self.a, 28, self.iw)        # coletado depois
        self.conferir_e_enviar(rw, self.v, 28, self.iw)
        ry = self.rel(self.y, self.iy)
        self.ler(ry, self.x, self.a, 2, self.iy)          # coletado antes, processado depois
        self.conferir_e_enviar(ry, self.x, 2, self.iy)
        self.cp.processar(rw, por=self.cpat)
        cat = self.cp.previa(ry)
        self.assertEqual([o.vinculo_id for o, _ in cat["antigas"]], [self.a.pk])
        self.cp.processar(ry, por=self.cpat)
        self.refresh(self.a)
        self.assertEqual((self.a.local, self.a.unidade), (self.v, self.w))

    def test_negativa_ignorada_se_bem_ja_esta_em_outra_sala(self):
        rw = self.rel(self.w, self.iw)
        self.ler(rw, self.v, self.a, 3, self.iw)
        self.conferir_e_enviar(rw, self.v, 3, self.iw)
        self.cp.processar(rw, por=self.cpat)
        ry = self.rel(self.y, self.iy)
        self.ler(ry, self.x, self.b, 25, self.iy)
        self.ler(ry, self.x, self.t, 25, self.iy)
        self.conferir_e_enviar(ry, self.x, 25, self.iy)  # a cadeira não deveria mais estar em X
        self.assertEqual(ry.observacoes.filter(tipo="nao_encontrado").count(), 0)
        self.cp.processar(ry, por=self.cpat)
        self.refresh(self.a)
        self.assertIsNone(self.a.nao_localizado_desde)

    def test_mesmo_numero_em_duas_salas_proximas_vai_para_decisao(self):
        ry = self.rel(self.y, self.iy)
        self.ler(ry, self.x, self.a, 10, self.iy)
        self.conferir_e_enviar(ry, self.x, 10, self.iy)
        rw = self.rel(self.w, self.iw)
        o = self.ler(rw, self.v, self.a, 12, self.iw)
        self.conferir_e_enviar(rw, self.v, 12, self.iw)
        self.assertEqual([x.pk for x, _ in self.cp.previa(rw)["dois_lugares"]], [o.pk])
        self.cp.processar(rw, por=self.cpat)
        self.refresh(self.a)
        self.assertEqual(self.a.local, self.x)  # não aplicado sem decisão

    def test_responsabilidade_individual_nao_muda_carga(self):
        rw = self.rel(self.w, self.iw)
        self.ler(rw, self.v, self.t, 8, self.iw)
        self.conferir_e_enviar(rw, self.v, 8, self.iw)
        self.cp.processar(rw, por=self.cpat)
        self.refresh(self.t)
        self.assertEqual((self.t.local, self.t.unidade), (self.v, self.y))

    def test_campo_alterado_depois_da_observacao_nao_e_sobrescrito(self):
        ry = self.rel(self.y, self.iy)
        self.ler(ry, self.x, self.b, 1, self.iy, estado="pessimo")
        self.conferir_e_enviar(ry, self.x, 1, self.iy)
        self.b.estado = "bom"
        self.b.save()  # CPAT corrigiu depois da coleta
        self.cp.processar(ry, por=self.cpat)
        self.refresh(self.b)
        self.assertEqual(self.b.estado, "bom")

    def test_metodo_com_lista_e_sala_nao_conferida(self):
        self.y.metodo = "lista"
        self.y.save()
        ry = self.rel(self.y, self.iy)
        self.assertFalse(ry.cega)
        self.ler(ry, self.x, self.a, 4, self.iy)
        self.ler(ry, self.x, self.b, 4, self.iy, encontrado=False)
        self.conferir_e_enviar(ry, self.x, 4, self.iy)
        neg = ry.observacoes.filter(tipo="nao_encontrado")
        self.assertEqual((neg.filter(deduzida=False).count(), neg.filter(deduzida=True).count()), (1, 1))
        rw = self.rel(self.w, self.iw)  # W não confere nenhuma sala
        with self.assertRaises(ValidationError):
            self.cp.enviar(rw, por=self.iw, chefe="c", supervisor="s", declaracao=True)

    def test_devolucao_e_permissoes(self):
        from django.urls import reverse
        ry = self.rel(self.y, self.iy)
        rw = self.rel(self.w, self.iw)
        self.client.force_login(self.iy)
        self.assertEqual(self.client.get(reverse("coleta_unidade", args=[rw.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("coleta_unidade", args=[ry.pk]) + f"?sala={self.x.pk}").status_code, 200)
        self.client.post(reverse("coleta_unidade", args=[ry.pk]), {"acao": "consultar", "sala": self.x.pk, "numero": self.b.numero.numero})
        self.client.post(reverse("coleta_unidade", args=[ry.pk]), {"acao": "registrar", "sala": self.x.pk, "numero": self.b.numero.numero, "confere": "1"})
        self.assertEqual(ry.observacoes.count(), 1)
        self.client.post(reverse("coleta_unidade", args=[ry.pk]), {"acao": "conferir", "sala": self.x.pk})
        self.client.post(reverse("enviar_relatorio", args=[ry.pk]), {"chefe": "C", "supervisor": "S", "declaracao": "1"})
        ry.refresh_from_db()
        self.assertEqual(ry.situacao, "enviado")
        self.assertEqual(self.client.get(reverse("processar_relatorio", args=[ry.pk])).status_code, 403)
        self.client.force_login(self.cpat)
        for nome, arg in [("campanhas", self.sere.pk), ("unidades", self.sere.pk), ("relatorio_unidade", ry.pk),
                          ("processar_relatorio", ry.pk), ("compliance", self.c.pk), ("problemas", self.sere.pk),
                          ("locais", self.sere.pk)]:
            self.assertEqual(self.client.get(reverse(nome, args=[arg])).status_code, 200, nome)
        self.assertEqual(self.client.get(reverse("unidades", args=[self.sere.pk]) + "?aba=depara").status_code, 200)
        self.client.post(reverse("relatorio_unidade", args=[ry.pk]), {"acao": "devolver", "motivo": "faltou a sala X"})
        ry.refresh_from_db()
        self.assertEqual(ry.situacao, "devolvido")
        self.assertEqual(ry.observacoes.filter(deduzida=True).count(), 2)
        self.cp.enviar(ry, por=self.iy, chefe="C", supervisor="S", declaracao=True)  # reenvio recalcula
        self.assertEqual(ry.observacoes.filter(deduzida=True).count(), 2)
        self.client.post(reverse("processar_relatorio", args=[ry.pk]), {"carga": "1"})
        ry.refresh_from_db()
        self.assertEqual(ry.situacao, "processado")

    def test_relatorio_mais_recente_aplicado_depois_de_outro_processado(self):
        rw = self.rel(self.w, self.iw)
        self.ler(rw, self.v, self.a, 1, self.iw)
        self.conferir_e_enviar(rw, self.v, 1, self.iw)
        self.cp.processar(rw, por=self.cpat)
        rc = self.rel(self.cgph, self.iw)
        self.ler(rc, self.d, self.a, 25, self.iw, estado="regular")
        self.conferir_e_enviar(rc, self.d, 25, self.iw)
        self.cp.processar(rc, por=self.cpat)
        self.refresh(self.a)
        self.assertEqual((self.a.local, self.a.unidade, self.a.estado), (self.d, self.cgph, "regular"))

    def test_api_da_coleta(self):
        from django.urls import reverse
        ry = self.rel(self.y, self.iy)
        url = reverse("api_coleta_unidade", args=[ry.pk])
        self.client.force_login(self.iy)
        r = self.client.post(url, {"acao": "consultar", "sala": self.x.pk, "numero": f"00{self.a.numero.numero}"}).json()
        self.assertEqual((r["cadastro"]["situacao"], r["cadastro"]["descricao"]), ("ativo", "Cadeira giratória"))
        r = self.client.post(url, {"acao": "registrar", "sala": self.x.pk, "numero": self.a.numero.numero, "confere": "1"}).json()
        self.assertEqual(r["obs"]["classe"], "ok")
        r = self.client.post(url, {"acao": "consultar", "sala": self.x.pk, "numero": "987654"}).json()
        self.assertEqual(r["cadastro"]["situacao"], "inexistente")
        r = self.client.post(url, {"acao": "desfazer", "sala": self.x.pk, "obs": ry.observacoes.get().pk}).json()
        self.assertTrue(r["desfeita"])
        self.client.force_login(self.iw)
        self.assertEqual(self.client.post(url, {"acao": "consultar", "sala": self.x.pk, "numero": "1"}).status_code, 403)

    def test_verificacao_parcial_na_sere_leva_a_carga_e_limpa_nao_localizado(self):
        from . import verificacao as vf
        self.a.nao_localizado_desde = date(2026, 3, 1)
        self.a.save()
        ver = vf.abrir(inventario=self.sere, usuario=self.cpat, tipo="parcial")
        _, leit = vf.registrar_leitura(verificacao=ver, local=self.v, numero=self.a.numero.numero, usuario=self.cpat)
        self.refresh(self.a)
        self.assertEqual((self.a.local, self.a.unidade, self.a.nao_localizado_desde), (self.v, self.w, None))
        vf.desfazer_leitura(leit)
        self.refresh(self.a)
        self.assertEqual((self.a.local, self.a.unidade, self.a.nao_localizado_desde), (self.x, self.y, date(2026, 3, 1)))


class GrafiaLocalTests(Base):
    def test_reaproveita_andar_e_sala_equivalentes(self):
        from .locais import criar_local
        from .models import Local
        inv = self.londres
        Local.objects.create(inventario=inv, predio="Anexo I", andar="6º andar", sala="634")
        l = criar_local(inv, "anexo i", "6", "Sala 634")
        self.assertEqual((l.predio, l.andar, l.sala), ("Anexo I", "6º andar", "634"))
        l2 = criar_local(inv, "Anexo I", "6o andar", "Sala 627")
        self.assertEqual((l2.andar, l2.sala), ("6º andar", "Sala 627"))
        self.assertEqual(inv.locais.count(), 2)


class TermosBuscaTests(TestCase):
    def test_aspas_formam_expressao(self):
        from .views import termos_busca
        self.assertEqual(termos_busca('"Fayga Ostrower" gravura'), ["Fayga Ostrower", "gravura"])
        self.assertEqual(termos_busca("“Fayga Ostrower”"), ["Fayga Ostrower"])
        self.assertEqual(termos_busca('Fayga "Ostrower'), ["Fayga", "Ostrower"])
        self.assertEqual(termos_busca('  ""  '), [])


class BuscaSemAcentoTests(TestCase):
    def test_sem_acento(self):
        from .busca import sem_acento
        self.assertEqual(sem_acento("Políptico ITAMARATY – Ç"), "poliptico itamaraty – c")

    def test_lookup_ignora_acentos_e_maiusculas(self):
        posto = Posto.objects.create(nome="E Teste")
        for nome in ["Brasília", "Bogotá", "100%_x"]:
            Posto.objects.create(nome=nome)
        self.assertEqual(list(Posto.objects.filter(nome__semacento="BRASILIA").values_list("nome", flat=True)), ["Brasília"])
        self.assertEqual(Posto.objects.filter(nome__semacento="bogotá").count(), 1)
        self.assertEqual(Posto.objects.filter(nome__semacento="0%_").count(), 1)
        self.assertEqual(Posto.objects.filter(nome__semacento="0%a").count(), 0)


class BaixaParcialTests(Base):
    DESC = ("FAQUEIRO, COM 605 PEÇAS, DE PRATA, COM AS SEGUINTES PEÇAS: 97 GARFOS PARA CARNE, 506 FACAS, "
            "2 COLHERES PARA PENEIRAR AÇÚCAR.")

    def test_sugestoes(self):
        self.assertEqual(s.sugestao_baixa_parcial(self.DESC), {"total": 605, "cabecalho": 605, "soma": 605})
        self.assertIn("COM 604 PEÇAS", s.descricao_apos_baixa(self.DESC, 1))
        self.assertEqual(s.valor_pro_rata(Decimal("400.48"), 1, 605), Decimal("0.66"))

    def test_registra_reavaliacao_e_historico(self):
        v = self.novo(descricao=self.DESC, conjunto=True)
        nova = s.descricao_apos_baixa(self.DESC, 1).replace("2 COLHERES", "1 COLHER")
        bp = s.baixa_parcial(vinculo=v, data=date(2024, 6, 1), expediente="MM 9", pecas="1 colher para peneirar açúcar",
                             quantidade=1, total_pecas=605, descricao_nova=nova)
        v.refresh_from_db()
        self.assertEqual((bp.valor_antes, bp.valor_baixado, v.valor_inicial), (Decimal("100"), Decimal("0.17"), Decimal("99.83")))
        self.assertIn("1 COLHER PARA PENEIRAR", v.descricao)
        self.assertIsNone(v.data_baixa)
        self.assertIn("Baixa parcial", v.history.first().history_change_reason)

    def test_regras(self):
        v = self.novo(descricao=self.DESC, conjunto=True)
        base = dict(vinculo=v, data=date(2024, 6, 1), expediente="MM 9", pecas="x", total_pecas=605)
        for kw in [dict(quantidade=605, descricao_nova="outra"), dict(quantidade=1, descricao_nova=self.DESC),
                   dict(quantidade=1, descricao_nova="outra", expediente=" "),
                   dict(quantidade=1, descricao_nova="outra", data=date(2023, 1, 1))]:
            with self.assertRaises(ValidationError):
                s.baixa_parcial(**{**base, **kw})

    def test_exige_marcacao_de_conjunto(self):
        v = self.novo(descricao=self.DESC)
        self.assertFalse(v.bem.conjunto)
        with self.assertRaises(ValidationError):
            s.baixa_parcial(vinculo=v, data=date(2024, 6, 1), expediente="MM 9", pecas="x", quantidade=1,
                            total_pecas=605, descricao_nova="outra")

    def test_avaliacao_de_candidatos_na_aba_problemas(self):
        from django.contrib.auth.models import User
        from django.urls import reverse
        from .models import Bem, PerfilUsuario
        from .problemas import candidatos_conjunto
        op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=op, tipo="operador").postos.set([self.seul.posto])
        self.client.force_login(op)
        a, b, c = self.novo(descricao="SERVIÇO DE CHÁ"), self.novo(descricao="CONJUNTO DE SOFÁ"), self.novo(descricao="MESA")
        Bem.objects.filter(pk__in=[a.bem_id, b.bem_id, c.bem_id]).update(conjunto=None)  # como vindos das planilhas
        self.assertEqual(set(candidatos_conjunto(self.seul)), {a, b})
        url = reverse("problemas", args=[self.seul.pk])
        self.assertContains(self.client.get(url), "Possíveis conjuntos de peças")
        self.client.post(url, {"acao": "conjunto_sim", "vinculo": [a.pk]})
        self.client.post(url, {"acao": "conjunto_nao", "vinculo": [b.pk, c.pk]})
        self.assertEqual([Bem.objects.get(pk=x.bem_id).conjunto for x in (a, b, c)], [True, False, None])
        self.assertFalse(candidatos_conjunto(self.seul).exists())
        self.assertContains(self.client.get(reverse("ficha", args=[a.pk])), "Baixa parcial")
        self.assertNotContains(self.client.get(reverse("ficha", args=[b.pk])), ">Baixa parcial<")

    def test_tela_confere_e_confirma(self):
        from django.contrib.auth.models import User
        from django.urls import reverse
        from .models import PerfilUsuario
        op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=op, tipo="operador").postos.set([self.seul.posto])
        self.client.force_login(op)
        v = self.novo(descricao=self.DESC, conjunto=True)
        url = reverse("baixa_parcial", args=[v.pk])
        self.assertContains(self.client.get(url), 'value="605"')
        dados = {"data": "2024-06-01", "expediente": "MM 9", "pecas": "1 colher", "quantidade": "1", "total_pecas": "605",
                 "descricao": self.DESC.replace("2 COLHERES", "1 COLHER")}
        r = self.client.post(url, dados)
        self.assertContains(r, "Confira antes de confirmar")
        self.assertContains(r, "COM 604 PEÇAS")
        v.refresh_from_db()
        self.assertEqual(v.descricao, self.DESC)  # nada gravado na conferência
        dados["descricao"] = r.context["form"].data["descricao"]
        r = self.client.post(url, {**dados, "confirmar": "1"})
        self.assertRedirects(r, reverse("ficha", args=[v.pk]))
        v.refresh_from_db()
        self.assertIn("COM 604 PEÇAS", v.descricao)
        self.assertContains(self.client.get(reverse("ficha", args=[v.pk])), "Baixas parciais")


class ObservacoesVerificacaoTests(VerificacaoParcialTests):
    def test_parcial_aplica_na_hora_e_desfaz(self):
        Vinculo.objects.filter(pk=self.mesa.pk).update(observacoes="antiga")
        _, l = self.vf.registrar_leitura(verificacao=self.p, local=None, numero=1, usuario=self.op)
        self.vf.registrar_observacoes(l, "antiga; pé solto")
        self.mesa.refresh_from_db()
        self.assertEqual(self.mesa.observacoes, "antiga; pé solto")
        self.vf.registrar_observacoes(l, "pé solto")  # alterar de novo guarda o valor original
        l.refresh_from_db()
        self.assertEqual(l.alteracoes["observacoes"]["antes"], "antiga")
        self.vf.desfazer_leitura(l)
        self.mesa.refresh_from_db()
        self.assertEqual(self.mesa.observacoes, "antiga")

    def test_completo_aplica_ao_fim(self):
        c = self.vf.abrir(inventario=self.londres, usuario=self.op)
        _, l = self.vf.registrar_leitura(verificacao=c, local=self.sala, numero=2, usuario=self.op)
        self.vf.registrar_observacoes(l, "encosto rasgado")
        self.cad.refresh_from_db()
        self.assertEqual(self.cad.observacoes, "")
        self.vf.encerrar(c, self.op)
        self.vf.aplicar_resultados(c, self.op)
        self.cad.refresh_from_db()
        self.assertEqual(self.cad.observacoes, "encosto rasgado")

    def test_api_e_correcao_da_cpat_pelas_listas(self):
        from django.contrib.auth.models import User
        from django.urls import reverse
        from .models import PerfilUsuario
        _, l = self.vf.registrar_leitura(verificacao=self.p, local=None, numero=1, usuario=self.op)
        self.client.force_login(self.op)
        r = self.client.post(reverse("api_acao", args=[l.pk]), {"acao": "observacoes", "texto": "risco no tampo"})
        self.assertIn("observações", r.json()["leitura"]["alteracoes"])
        url = reverse("verificacao", args=[self.p.pk])
        self.assertNotContains(self.client.get(url), "?verificacao=")  # operador não vê "corrigir"
        cp = User.objects.create_user("cp", password="x")
        PerfilUsuario.objects.create(usuario=cp, tipo="cpat")
        self.client.force_login(cp)
        self.assertContains(self.client.get(url), f"?verificacao={self.p.pk}")
        ed = reverse("editar", args=[self.mesa.pk]) + f"?verificacao={self.p.pk}&lista=1"
        self.assertContains(self.client.get(ed), "correção da CPAT")
        dados = {k: v for k, v in self.client.get(ed).context["form"].initial.items() if v is not None}
        dados.update(descricao="Mesa de reunião", estado="bom", conta=self.conta.pk, data_incorporacao="2024-01-10",
                     expediente_incorporacao="MM 1", valor_inicial="100", local="", observacoes="risco no tampo")
        r = self.client.post(ed, dados)
        self.assertRedirects(r, url + "?lista=1")
        self.mesa.refresh_from_db()
        self.assertEqual(self.mesa.descricao, "Mesa de reunião")
        self.assertIn("Correção da CPAT", self.mesa.history.first().history_change_reason)


class ContabilidadeTests(Base):
    def setUp(self):
        super().setUp()
        from . import contabilidade as ct
        self.ct = ct

    def test_primeira_parcela_no_fim_do_primeiro_mes_completo(self):
        m = lambda aq, em: self.ct.meses_depreciados(aq, em, 120)
        for aq in (date(2026, 12, 7), date(2027, 1, 1)):
            self.assertEqual([m(aq, date(2027, 1, 30)), m(aq, date(2027, 1, 31)), m(aq, date(2027, 2, 28))], [0, 1, 2])
        aq = date(2027, 1, 2)
        self.assertEqual([m(aq, date(2027, 1, 31)), m(aq, date(2027, 2, 27)), m(aq, date(2027, 2, 28))], [0, 0, 1])
        self.assertEqual(m(date(2000, 1, 1), date(2027, 1, 1)), 120)  # limitado à vida útil

    def test_truncamento_exato(self):
        # 209 × (1 − 0,2) ÷ 120 × 45 = 62,70 exatos (em ponto flutuante daria 62,6999…)
        self.assertEqual(self.ct.depreciacao(Decimal("209"), Decimal("0.2"), 120, date(2022, 8, 15), date(2026, 5, 31)),
                         Decimal("62.70"))

    def _rel(self, ano, mes, inventarios=None):
        qs = Vinculo.objects.filter(numero__inventario__in=inventarios or [self.seul])
        return self.ct.relatorio(qs, *self.ct.mes(ano, mes))

    def test_incorporacao_e_depreciacao_mensal(self):
        self.novo()  # 10/01/2024, 100,00: 0,75 por mês a partir de fevereiro
        jan, fev = self._rel(2024, 1), self._rel(2024, 2)
        (lj,), (lf,) = jan.linhas, fev.linhas
        self.assertEqual((lj.incorporacoes, lj.saldo_final, lj.depr_final), (Decimal("100"), Decimal("100"), 0))
        self.assertEqual((lf.saldo_inicial, lf.depr_inicial, lf.depr_periodo, lf.depr_final),
                         (Decimal("100"), 0, Decimal("0.75"), Decimal("0.75")))
        self.assertTrue(jan.confere and fev.confere)

    def test_transferencia_no_posto_soma_zero_e_mantem_depreciacao(self):
        res = Inventario.objects.create(posto=self.seul.posto, nome="Residência", moeda="USD")
        v = self.novo()
        s.transferir(vinculo_origem=v, inventario_destino=res, data=date(2024, 3, 15), expediente="MM 2",
                     valor_inicial=Decimal("100"))
        rel = self._rel(2024, 3, [self.seul, res])
        (l,) = rel.linhas
        self.assertEqual((l.transf_entrada, l.transf_saida, l.transferencias), (Decimal("100"), Decimal("100"), 0))
        self.assertEqual(l.depr_transferencias, 0)
        self.assertEqual((l.saldo_final, l.depr_final), (Decimal("100"), Decimal("1.50")))
        self.assertTrue(rel.confere)
        self.assertEqual({m.tipo for m in rel.movimentos},
                         {"transferência entre inventários (entrada)", "transferência entre inventários (saída)"})

    def test_baixa_parcial_e_reavaliacao(self):
        v = self.novo(descricao="JOGO, COM 100 PEÇAS", conjunto=True)
        s.baixa_parcial(vinculo=v, data=date(2024, 3, 15), expediente="MM 3", pecas="50 peças", quantidade=50,
                        total_pecas=100, descricao_nova="JOGO, COM 50 PEÇAS")
        fev, mar = self._rel(2024, 2), self._rel(2024, 3)
        self.assertEqual(fev.linhas[0].saldo_final, Decimal("100"))  # mês anterior: valor de então
        (l,) = mar.linhas
        self.assertEqual((l.reavaliacoes, l.saldo_final), (Decimal("50"), Decimal("50")))
        # em 15/03: 0,75 (100) → 0,37 (50); em 31/03: 2 meses sobre 50 = 0,75
        self.assertEqual((l.depr_reavaliacoes, l.depr_final), (Decimal("0.38"), Decimal("0.75")))
        self.assertTrue(mar.confere)

    def test_bens_de_terceiros_nome_padronizado_e_fora_da_soma(self):
        t = Inventario.objects.create(posto=self.seul.posto, nome="bens de TERCEIROS", moeda="USD")
        self.assertEqual((t.nome, t.terceiros), ("Bens de terceiros", True))
        self.novo(t)
        self.novo()
        rel = self._rel(2024, 1, [self.seul, t])
        self.assertEqual(rel.linhas[0].saldo_final, Decimal("100"))

    def test_telas(self):
        from django.contrib.auth.models import User
        from django.urls import reverse
        from .models import PerfilUsuario
        u = User.objects.create_user("u")
        self.client.force_login(u)
        self.novo()
        Posto.objects.filter(pk=self.londres.posto_id).update(siafizado=False)
        # consolidado dos não siafizados: só EFNY e CPAT
        self.assertEqual(self.client.get(reverse("contabilidade_efny")).status_code, 403)
        self.assertEqual(self.client.get(reverse("contabilidade_posto", args=[self.londres.posto_id])).status_code, 403)
        self.assertNotContains(self.client.get(reverse("inicio")), "EFNY - Não Siafizados")
        PerfilUsuario.objects.create(usuario=u, tipo="efny")
        self.assertContains(self.client.get(reverse("inicio")), "EFNY - Não Siafizados")
        r = self.client.get(reverse("contabilidade_posto", args=[self.seul.posto_id]), {"mes": "2024-02"})
        self.assertContains(r, "123110303")
        self.assertContains(r, "-0,75")
        r = self.client.get(reverse("contabilidade_efny"), {"mes": "2024-02"})
        self.assertContains(r, "CG Londres")  # posto não siafizado em GBP fica fora e é apontado
        self.assertContains(r, "GBP – fora")
        Posto.objects.filter(pk=self.seul.posto_id).update(siafizado=False)
        r = self.client.get(reverse("contabilidade_efny"), {"mes": "2024-02"})
        (seul,) = [x for x in r.context["resumo_postos"] if x["posto"].pk == self.seul.posto_id]
        self.assertEqual((seul["ativos"], seul["saldo"]), (1, Decimal("100")))
        self.assertEqual((seul["ultima"]["data"], seul["ultima"]["tipo"], seul["ultima"]["meses"]),
                         (date(2024, 1, 10), "incorporação", 1))
        self.assertEqual(seul["linhas"][0].pct, 100)
        x = self.client.get(reverse("contabilidade_efny"), {"mes": "2024-02", "formato": "xlsx", "bens": "1"})
        self.assertEqual(x["Content-Type"].split(";")[0], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        import io, openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(x.content))
        self.assertEqual(wb.sheetnames, ["Conta x Depreciação", "Bens", "Movimentações", "Postos"])
        self.assertEqual(wb["Conta x Depreciação"]["A6"].value, "123110303")
        self.assertEqual(wb["Conta x Depreciação"]["I7"].value, -0.75)
        self.assertEqual(wb["Bens"]["D2"].value, "Laminadora")
        x = self.client.get(reverse("contabilidade_efny"), {"mes": "2024-02", "formato": "xlsx"})
        self.assertEqual(openpyxl.load_workbook(io.BytesIO(x.content)).sheetnames,
                         ["Conta x Depreciação", "Movimentações", "Postos"])
        self.assertContains(r, f'data-id="c{self.conta.pk}-p{self.seul.posto_id}"')
        self.assertContains(r, f'data-id="c{self.conta.pk}-i{self.seul.pk}"')
        r = self.client.get(reverse("contabilidade_itens"), {"inventario": self.seul.pk, "conta": self.conta.pk,
                                                              "inicio": "2024-01-01", "fim": "2024-01-31", "pai": "x"})
        self.assertContains(r, "Laminadora")
        self.assertContains(r, "incorporado em 10/01/2024")
        self.assertContains(r, "incorporação")



class PerfilEfnyTests(Base):
    def test_pedido_efny_aprovado_mantem_perfil_anterior(self):
        from django.contrib.auth.models import User
        from . import pedidos_acesso
        from .models import PerfilUsuario
        from .permissoes import ve_efny
        cpat = User.objects.create_user("cpat")
        PerfilUsuario.objects.create(usuario=cpat, tipo="cpat")
        op = User.objects.create_user("op")
        PerfilUsuario.objects.create(usuario=op, tipo="operador").postos.set([self.seul.posto])
        self.assertFalse(ve_efny(op))
        sol = pedidos_acesso.solicitar(usuario=op, tipo="efny", postos=[], justificativa="trabalho no EFNY")
        pedidos_acesso.aprovar(sol, por=cpat)
        op.perfil.refresh_from_db()
        self.assertEqual((op.perfil.tipo, op.perfil.efny), ("operador", True))
        self.assertTrue(ve_efny(op))
        novo = User.objects.create_user("novo")
        pedidos_acesso.aprovar(pedidos_acesso.solicitar(usuario=novo, tipo="efny", postos=[], justificativa="x"), por=cpat)
        self.assertEqual(novo.perfil.tipo, "efny")
        self.assertTrue(ve_efny(novo) and ve_efny(cpat))


class CorrecoesCpatTests(Base):
    def test_eliminar_registro_no_meio_vira_vago_e_no_fim_libera(self):
        a, b, c = self.novo(), self.novo(), self.novo()
        self.assertEqual(s.eliminar_registro(vinculo=b, motivo="duplicado", data=date(2024, 2, 1)), "vago")
        n2 = Numero.objects.get(inventario=self.seul, numero=2)
        self.assertIsNone(n2.bem_id)
        self.assertIn("duplicado", n2.observacao)
        self.assertEqual(s.eliminar_registro(vinculo=c, motivo="engano", data=date(2024, 2, 1)), "liberado")
        self.assertFalse(Numero.objects.filter(inventario=self.seul, numero=3).exists())
        self.assertEqual(self.novo().numero.numero, 3)

    def test_eliminar_exige_bem_sem_trajetoria(self):
        v = self.novo()
        s.transferir(vinculo_origem=v, inventario_destino=self.londres, data=date(2024, 3, 1), expediente="MM 2",
                     valor_inicial=Decimal("100"))
        with self.assertRaises(ValidationError):
            s.eliminar_registro(vinculo=v, motivo="x", data=date(2024, 3, 2))

    def test_tela_so_para_cpat(self):
        from django.contrib.auth.models import User
        from django.urls import reverse
        from .models import PerfilUsuario
        v = self.novo()
        op = User.objects.create_user("op")
        PerfilUsuario.objects.create(usuario=op, tipo="operador").postos.set([self.seul.posto])
        self.client.force_login(op)
        self.assertEqual(self.client.get(reverse("eliminar_registro", args=[v.pk])).status_code, 403)
        cp = User.objects.create_user("cp")
        PerfilUsuario.objects.create(usuario=cp, tipo="cpat")
        self.client.force_login(cp)
        r = self.client.post(reverse("eliminar_registro", args=[v.pk]), {"motivo": "duplicado"})
        self.assertRedirects(r, reverse("inventario", args=[self.seul.pk]))


class TerceirosSemContaTests(Base):
    def test_conta_facultativa_so_em_terceiros(self):
        t = Inventario.objects.create(posto=self.seul.posto, nome="Bens de terceiros", moeda="USD")
        v = s.incorporar(inventario=t, conta=None, data=date(2024, 1, 1), expediente="MM 1", forma=F.OUTRA,
                         descricao="Impressora da empresa X, locação")
        self.assertIsNone(v.bem.conta)
        with self.assertRaises(ValidationError):
            s.incorporar(inventario=self.seul, conta=None, data=date(2024, 1, 1), expediente="MM 1", forma=F.COMPRA,
                         descricao="Mesa")
        with self.assertRaises(ValidationError):  # terceiros → patrimônio é incorporação, não transferência
            s.transferir(vinculo_origem=v, inventario_destino=self.seul, data=date(2024, 2, 1), expediente="MM 2",
                         valor_inicial=Decimal("10"))

    def test_ruim_vira_pessimo_na_importacao(self):
        from .importacao.planilha import ESTADOS
        self.assertEqual(ESTADOS["RUIM"], "pessimo")
        self.assertNotIn("ruim", Vinculo.Estado.values)


class TransitoTests(Base):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario
        self.v = self.novo(observacoes="Cadeira da sala 2")
        self.op_seul = User.objects.create_user("seul")
        PerfilUsuario.objects.create(usuario=self.op_seul, tipo="operador").postos.set([self.seul.posto])
        self.op_lon = User.objects.create_user("lon")
        PerfilUsuario.objects.create(usuario=self.op_lon, tipo="operador").postos.set([self.londres.posto])

    def test_envio_mantem_ativo_e_chegada_conclui_com_anotacoes(self):
        t = s.enviar_para_posto(vinculo=self.v, posto_destino=self.londres.posto, data=date(2024, 3, 1),
                                expediente="MM 10")
        self.v.refresh_from_db()
        self.assertIsNone(self.v.data_baixa)
        self.assertIn("Item em trânsito para CG Londres desde 01/03/2024, conforme expediente MM 10",
                      self.v.observacoes)
        with self.assertRaises(ValidationError):  # valor é informado por quem recebe
            s.receber(vinculo_origem=self.v, inventario_destino=self.londres, data=date(2024, 3, 20),
                      expediente="MM 10", valor_inicial=None)
        novo = s.receber(vinculo_origem=self.v, inventario_destino=self.londres, data=date(2024, 3, 20),
                         expediente="MM 10", valor_inicial=Decimal("80"))
        self.v.refresh_from_db()
        t.refresh_from_db()
        self.assertEqual((t.situacao, t.vinculo_destino), ("recebido", novo))
        self.assertEqual(self.v.data_baixa, date(2024, 3, 20))
        self.assertNotIn("em trânsito", self.v.observacoes)
        self.assertIn("Bem transferido para CG Londres, conforme expediente MM 10.", self.v.observacoes)
        self.assertIn("Bem transferido de E Seul, onde estava incorporado com o número de patrimônio 1",
                      novo.observacoes)
        self.assertEqual((novo.bem_id, novo.valor_inicial), (self.v.bem_id, Decimal("80")))

    def test_bem_em_transito_nao_pode_ser_baixado(self):
        t = s.enviar_para_posto(vinculo=self.v, posto_destino=self.londres.posto, data=date(2024, 3, 1),
                                expediente="MM 10")
        outro = self.novo()
        with self.assertRaises(ValidationError):
            s.baixar(vinculo=self.v, data=date(2024, 3, 5), expediente="MM 12")
        with self.assertRaises(ValidationError):
            s.baixar_lote(vinculos=[self.v, outro], data=date(2024, 3, 5), expediente="MM 12")
        outro.refresh_from_db()
        self.assertIsNone(outro.data_baixa)  # lote: nada é gravado
        s.cancelar_transito(transito=t, motivo="desistência")
        s.baixar(vinculo=self.v, data=date(2024, 3, 7), expediente="MM 12")
        self.v.refresh_from_db()
        self.assertEqual(self.v.data_baixa, date(2024, 3, 7))

    def test_bem_em_transito_nao_pode_ser_alterado(self):
        s.enviar_para_posto(vinculo=self.v, posto_destino=self.londres.posto, data=date(2024, 3, 1),
                            expediente="MM 10")
        v = Vinculo.objects.get(pk=self.v.pk)
        v.estado = "pessimo"
        with self.assertRaises(ValidationError):
            v.save()
        residencia = Inventario.objects.create(posto=self.seul.posto, nome="Residência", moeda="USD")
        with self.assertRaises(ValidationError):  # transferência dentro do posto
            s.transferir(vinculo_origem=v, inventario_destino=residencia, data=date(2024, 3, 5),
                         expediente="MM 13", valor_inicial=Decimal("1"))
        with self.assertRaises(ValidationError):
            s.eliminar_registro(vinculo=v, motivo="equívoco", data=date(2024, 3, 5))

    def test_cancelamento_restaura_observacoes_e_bloqueios(self):
        t = s.enviar_para_posto(vinculo=self.v, posto_destino=self.londres.posto, data=date(2024, 3, 1),
                                expediente="MM 10")
        with self.assertRaises(ValidationError):
            s.enviar_para_posto(vinculo=self.v, posto_destino=self.londres.posto, data=date(2024, 3, 2),
                                expediente="MM 11")
        res = Inventario.objects.create(posto=self.seul.posto, nome="Residência", moeda="USD")
        with self.assertRaises(ValidationError):  # em trânsito para outro posto
            s.receber(vinculo_origem=self.v, inventario_destino=res, data=date(2024, 3, 5), expediente="MM 12",
                      valor_inicial=Decimal("100"))
        s.cancelar_transito(transito=t, motivo="desistência")
        self.v.refresh_from_db()
        self.assertEqual(self.v.observacoes, "Cadeira da sala 2")
        with self.assertRaises(ValidationError):  # mesmo posto: transferência direta
            s.enviar_para_posto(vinculo=self.v, posto_destino=self.seul.posto, data=date(2024, 3, 2),
                                expediente="MM 11")

    def test_destino_puxa_sem_envio(self):
        novo = s.receber(vinculo_origem=self.v, inventario_destino=self.londres, data=date(2024, 4, 1),
                         expediente="MM 20", valor_inicial=Decimal("80"))
        self.assertEqual(novo.forma_incorporacao, "transferencia")

    def test_telas_e_permissoes(self):
        from django.urls import reverse
        self.client.force_login(self.op_seul)
        r = self.client.post(reverse("enviar_para_posto", args=[self.v.pk]),
                             {"posto_destino": self.londres.posto_id, "data": "2024-03-01", "expediente": "MM 10"})
        self.assertRedirects(r, reverse("ficha", args=[self.v.pk]))
        t = self.v.transitos.get()
        self.assertContains(self.client.get(reverse("ficha", args=[self.v.pk])), "Em trânsito para")
        self.assertEqual(self.client.get(reverse("receber_transito", args=[t.pk])).status_code, 403)
        self.client.force_login(self.op_lon)
        self.assertContains(self.client.get(reverse("posto", args=[self.londres.posto_id])), "Confirmar chegada")
        r = self.client.post(reverse("receber_transito", args=[t.pk]),
                             {"inventario": self.londres.pk, "data": "2024-03-20", "expediente": "MM 10",
                              "valor_inicial": "80"})
        t.refresh_from_db()
        self.assertEqual(t.situacao, "recebido")
        self.assertRedirects(r, reverse("ficha", args=[t.vinculo_destino_id]))


class ManualTests(Base):
    def test_manual_exige_login(self):
        from django.contrib.auth.models import User
        from django.urls import reverse
        self.assertEqual(self.client.get(reverse("manual")).status_code, 302)
        self.client.force_login(User.objects.create_user("u"))
        r = self.client.get(reverse("manual"))
        self.assertIn(r.status_code, (200, 404))  # 404 se o arquivo não estiver em documentos/


class ConjuntoTests(Base):
    def test_caracteristicas_nao_sao_pecas(self):
        d = "Estante (rack) de ferro com 3 prateleiras para baterias, peso: 30 kg/cada, cor: marrom."
        self.assertIsNone(s.sugestao_baixa_parcial(d)["total"])
        self.assertIsNone(s.sugestao_baixa_parcial("ARMÁRIO DE METAL COM 2 PORTAS E 4 PRATELEIRAS")["total"])


class ImportacaoWebTests(Base):
    """Importação de planilha pela CPAT: simulação, confirmação e inventário provisório."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        from .models import PerfilUsuario
        self.cpat = User.objects.create_user("cp", password="x")
        PerfilUsuario.objects.create(usuario=self.cpat, tipo="cpat")
        self.op = User.objects.create_user("op", password="x")
        PerfilUsuario.objects.create(usuario=self.op, tipo="operador").postos.set([self.londres.posto])
        self.client.force_login(self.cpat)

    def planilha(self, extras=()):
        import io, openpyxl
        from django.core.files.uploadedfile import SimpleUploadedFile
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Inventário"
        ws["E6"] = "GBP"
        cab = ["Número", "Conta SIAFI", "Descrição", "Estado", "Valor inicial", "Data de aquisição",
               "Data de incorporação", "Expediente de incorporação", "Data de baixa", "Expediente de baixa",
               "Observações", "Localização", "Responsável"]
        for col, nome in enumerate(cab, 1):
            ws.cell(row=8, column=col, value=nome)
        linhas = [[1, 123110303, "MESA", "BOM", 100, None, date(2020, 1, 5), "MM 1"],
                  [2, None, "VAGO"],
                  [3, 123110999, "CADEIRA", "REGULAR", 50, None, date(2021, 3, 1), "MM 2"], *extras]
        for i, l in enumerate(linhas, 9):
            for col, val in enumerate(l, 1):
                ws.cell(row=i, column=col, value=val)
        conf = wb.create_sheet("Configurações")
        conf.append(["grupo", "", "", "", "", "conta", "descrição"])
        conf.append([42, "", "", "", "", 123110303, "MOBILIARIO EM GERAL"])
        conf.append([99, "", "", "", "", 123110999, "CONTA NOVA"])
        buf = io.BytesIO()
        wb.save(buf)
        return SimpleUploadedFile("Atenas.xlsx", buf.getvalue())

    def enviar(self, **extra):
        from django.urls import reverse
        dados = {"arquivo": self.planilha(), "novo_posto": "E Atenas", "cidade": "Atenas", "pais": "Grécia",
                 "continente": "Europa", "siafizado": "nao", "inventario": "Chancelaria", "moeda": ""}
        dados.update(extra)
        return self.client.post(reverse("importar_planilha"), dados)

    def test_simulacao_nao_grava_e_confirmacao_cria_inventario_provisorio(self):
        from django.urls import reverse
        from .models import ImportacaoPlanilha
        r = self.enviar()
        self.assertContains(r, "Simulação: nada foi gravado")
        self.assertContains(r, "Conta nova, com parâmetros de depreciação padrão")
        self.assertFalse(Posto.objects.filter(nome="E Atenas").exists())
        self.assertFalse(Conta.objects.filter(codigo="123110999").exists())
        token = self.client.session["importacao_pendente"]["token"]
        r = self.client.post(reverse("importar_planilha"), {"acao": "confirmar", "token": token})
        inv = Inventario.objects.get(posto__nome="E Atenas", nome="Chancelaria")
        self.assertRedirects(r, reverse("inventario", args=[inv.pk]))
        self.assertTrue(inv.provisorio)
        self.assertEqual(inv.posto.siafizado, False)
        self.assertEqual(inv.numeros.count(), 3)
        imp = ImportacaoPlanilha.objects.get(inventario=inv)
        self.assertEqual((imp.bens_importados, imp.vagos_importados, imp.contas_criadas), (2, 1, 1))
        self.assertContains(self.client.get(reverse("relatorio_importacao", args=[inv.pk])), "CONTA NOVA")

    def test_numero_repetido_nenhuma_linha_importada(self):
        import tempfile
        from .importacao.planilha import importar
        arq = self.planilha(extras=[[3, 123110303, "ARMÁRIO", "BOM", 70, None, date(2021, 3, 1), "MM 2"]])
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as tmp:
            tmp.write(arq.read())
            tmp.flush()
            res = importar(tmp.name, "E Atenas", "Chancelaria")
        inv = Inventario.objects.get(posto__nome="E Atenas")
        self.assertFalse(inv.numeros.filter(numero=3).exists())
        self.assertEqual(len([o for o in res.ocorrencias if o.categoria.startswith("Número repetido")]), 2)

    def test_so_cpat_importa(self):
        from django.urls import reverse
        self.client.force_login(self.op)
        self.assertEqual(self.client.get(reverse("importar_planilha")).status_code, 403)

    def test_provisorio_bloqueia_operacoes_e_pode_ser_apagado(self):
        from django.urls import reverse
        self.enviar(novo_posto="", posto=self.londres.posto.pk, inventario="Residência")
        token = self.client.session["importacao_pendente"]["token"]
        self.client.post(reverse("importar_planilha"), {"acao": "confirmar", "token": token})
        inv = Inventario.objects.get(posto=self.londres.posto, nome="Residência")
        self.assertTrue(inv.provisorio)
        for u in (self.cpat, self.op):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse("incorporar", args=[inv.pk])).status_code, 403)
        v = Vinculo.objects.get(numero__inventario=inv, numero__numero=1)
        with self.assertRaises(ValidationError):
            s.transferir(vinculo_origem=v, inventario_destino=self.londres, data=date(2024, 1, 1),
                         expediente="MM 3", valor_inicial=Decimal("1"))
        self.client.force_login(self.cpat)
        self.client.post(reverse("apagar_inventario", args=[inv.pk]))
        self.assertFalse(Inventario.objects.filter(pk=inv.pk).exists())
        from .models import Bem
        self.assertFalse(Bem.objects.filter(vinculos__isnull=True).exists())
        self.assertTrue(Conta.objects.filter(codigo="123110999").exists())

    def test_liberado_admite_operacoes_e_nao_pode_ser_apagado(self):
        from django.urls import reverse
        self.enviar()
        token = self.client.session["importacao_pendente"]["token"]
        self.client.post(reverse("importar_planilha"), {"acao": "confirmar", "token": token})
        inv = Inventario.objects.get(posto__nome="E Atenas")
        self.client.post(reverse("liberar_inventario", args=[inv.pk]))
        inv.refresh_from_db()
        self.assertFalse(inv.provisorio)
        self.assertEqual(self.client.get(reverse("incorporar", args=[inv.pk])).status_code, 200)
        with self.assertRaises(ValidationError):
            s.apagar_inventario_provisorio(inv)


class DataTextoTests(TestCase):
    def test_ano_de_dois_digitos_nunca_futuro(self):
        from .importacao.planilha import _data_texto
        self.assertEqual(_data_texto("25-ago-26"), date(2026, 8, 25))
        self.assertEqual(_data_texto("10-mai-85"), date(1985, 5, 10))
        self.assertEqual(_data_texto("10-mai-1985"), date(1985, 5, 10))
