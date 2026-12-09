"""Importação de uma planilha de patrimônio (modelo CPAT) para um inventário.

Lê somente as colunas A–P da tabela Inventario_geral, E6 (moeda) e a aba Configurações (contas).
Ignora as células de período/relatório e as abas contábeis. Não corrige dados: o que não puder ser
importado com segurança fica fora e vai para o relatório de ocorrências, para tratamento caso a caso.

Cada linha importada vira um Bem + Numero + Vinculo com forma "não informada". Linhas de transferência
entre inventários aparecem como bens independentes; a ligação entre elas é tarefa posterior.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import openpyxl
from django.db import transaction
from simple_history.utils import bulk_create_with_history

from ..models import Bem, Conta, Inventario, Numero, Posto, Vinculo

MOEDAS = {"GBP": "GBP", "£": "GBP", "USD": "USD", "US$": "USD", "$": "USD", "EUR": "EUR", "€": "EUR",
          "BRL": "BRL", "R$": "BRL"}
ESTADOS = {"BOM": "bom", "REGULAR": "regular", "RUIM": "pessimo", "PÉSSIMO": "pessimo", "PESSIMO": "pessimo", "PÉSSIMA": "pessimo", "PESSIMA": "pessimo",
           "INSERVÍVEL": "inservivel", "INSERVIVEL": "inservivel"}
VAGOS = {"VAGO", "NÚMERO VAGO", "NUMERO VAGO"}
# Colunas obrigatórias (localizadas pelo nome do cabeçalho, em qualquer posição)
COLUNAS = ["Número", "Conta SIAFI", "Descrição", "Estado", "Valor inicial", "Data de aquisição",
           "Data de incorporação", "Expediente de incorporação", "Data de baixa", "Expediente de baixa",
           "Observações", "Localização", "Responsável"]
# Opcionais: existem só em alguns modelos (ex.: SERE não tem grupo antigo e tem as colunas SIADS)
OPCIONAIS = {"Grupo antigo": ["Grupo antigo"], "Código SIADS": ["Código SIADS"], "Descrição SIADS": ["Descrição SIADS"],
             "Unidade responsável": ["Unidade Responsável", "Unidade Respósavel", "Unidade responsável", "Unidade Responsavel"]}
# Grafias alternativas de colunas obrigatórias (comparação sem diferenciar maiúsculas)
VARIANTES = {"Data de baixa": ["Data da baixa"]}
# Abas aceitas para a tabela de bens: modelo CPAT ("Inventário") e planilha da SERE ("Inventário ATIVO")
ABAS = ["Inventário", "Inventário ATIVO"]


@dataclass
class Ocorrencia:
    categoria: str
    numero: object
    descricao: str
    detalhe: str
    importado: bool


@dataclass
class Resultado:
    arquivo: str
    posto: str
    inventario: str
    moeda: str = ""
    linhas_lidas: int = 0
    bens_importados: int = 0
    vagos_importados: int = 0
    ocorrencias: list = field(default_factory=list)
    contas_criadas: int = 0

    def add(self, categoria, linha, detalhe, importado):
        num = linha.get("Número") if linha else None
        desc = str(linha.get("Descrição") or "").strip()[:80] if linha else ""
        self.ocorrencias.append(Ocorrencia(categoria, num, desc, detalhe, importado))


class ErroImportacao(Exception):
    pass


_GREGO = re.compile(r"[\u0370-\u03ff]")
_PALAVRA_GREGA = re.compile(r"[\u0370-\u03ff]{3,}")


def _corrigir_grafia(t):
    """Conserta dois defeitos vindos do Excel:
    - "_x000D_": quebra de linha do Windows gravada como texto;
    - acentos trocados por letras gregas, quando a planilha foi salva num Windows em grego (página de código
      1253 lida como 1252): "INSERVΝVEL" → "INSERVÍVEL", "Nϊmero" → "Número". Texto em grego de verdade
      (três letras gregas seguidas) não é tocado."""
    t = t.replace("_x000D_", "").replace("\r", "")
    if _GREGO.search(t) and not _PALAVRA_GREGA.search(t):
        def troca(m):
            try:
                return m.group().encode("cp1253").decode("cp1252")
            except (UnicodeEncodeError, UnicodeDecodeError):
                return m.group()
        t = _GREGO.sub(troca, t)
    return t


def _texto(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return _corrigir_grafia(str(v)).strip()


def _inteiro(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


MESES = {"jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6, "jul": 7, "ago": 8, "set": 9,
         "out": 10, "nov": 11, "dez": 12}


def _data_texto(v):
    """Data digitada como texto no formato do Excel em português: '25-ago-26' → 25/08/2026.
    Ano de dois dígitos: século XXI, salvo se resultar em ano futuro ('10-mai-85' → 1985)."""
    if not isinstance(v, str):
        return None
    partes = v.strip().lower().split("-")
    if len(partes) != 3 or partes[1] not in MESES or not (partes[0].isdigit() and partes[2].isdigit()):
        return None
    ano = int(partes[2])
    if ano < 100:
        ano += 2000 if 2000 + ano <= date.today().year else 1900
    try:
        return date(ano, MESES[partes[1]], int(partes[0]))
    except ValueError:
        return None


def _data(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return _data_texto(v)


def _decimal(v):
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def importar_contas(wb, resultado):
    """Garante as contas da aba Configurações (colunas A=grupo antigo, F=conta, G=descrição)."""
    ws = wb["Configurações"]
    for linha in ws.iter_rows(min_row=2, max_col=7, values_only=True):
        grupo, codigo, desc = _inteiro(linha[0]), _inteiro(linha[5]), _texto(linha[6])
        if codigo is None:  # 'indefinido', 'rel. carga', vazio: não são contas
            continue
        conta, criada = Conta.objects.get_or_create(
            codigo=str(codigo), defaults={"descricao": desc, "grupo_antigo": grupo}
        )
        if criada:
            resultado.contas_criadas += 1
            resultado.add("Conta nova, com parâmetros de depreciação padrão", None,
                          f"conta {codigo} '{desc}': criada com valor residual de {conta.valor_residual:.0%} e vida "
                          f"útil de {conta.vida_util_meses} meses. Conferir na administração (Contas).", True)
        elif conta.grupo_antigo != grupo or conta.descricao != desc:
            resultado.add("Configurações divergentes da tabela de contas", None,
                          f"conta {codigo}: planilha grupo={grupo} '{desc}'; tabela grupo={conta.grupo_antigo} "
                          f"'{conta.descricao}'", True)


def _aba(wb):
    for nome in ABAS:
        if nome in wb.sheetnames:
            return wb[nome]
    raise ErroImportacao(f"Nenhuma das abas {ABAS} encontrada.")


def _normalizar_cabecalho(valores):
    """Mapeia cada célula do cabeçalho para o nome canônico (sem diferenciar maiúsculas)."""
    canonicos = {c.casefold(): c for c in COLUNAS}
    for nome, variantes in list(OPCIONAIS.items()) + list(VARIANTES.items()):
        for v in variantes + [nome]:
            canonicos[v.casefold()] = nome
    return [canonicos.get(_texto(v).casefold(), _texto(v)) for v in valores]


def ler_linhas(wb):
    ws = _aba(wb)
    cabecalho, linhas = None, []
    for valores in ws.iter_rows(max_col=40, values_only=True):
        if cabecalho is None:
            if valores and _texto(valores[0]) == "Número":
                cabecalho = _normalizar_cabecalho(valores)
                faltando = [c for c in COLUNAS if c not in cabecalho]
                if faltando:
                    raise ErroImportacao(f"Colunas ausentes no cabeçalho: {faltando}")
            continue
        if valores[0] in (None, "") and all(v in (None, "") for v in valores[:17]):
            continue
        linhas.append(dict(zip(cabecalho, valores)))
    if cabecalho is None:
        raise ErroImportacao("Cabeçalho 'Número' não encontrado na aba Inventário.")
    return linhas


def _faixas(numeros):
    numeros = sorted(numeros)
    faixas, ini = [], None
    for i, n in enumerate(numeros):
        if ini is None:
            ini = n
        if i + 1 == len(numeros) or numeros[i + 1] != n + 1:
            faixas.append(f"{ini}" if ini == n else f"{ini}–{n}")
            ini = None
    return faixas


@transaction.atomic
def importar(caminho, posto_nome, inventario_nome, moeda=None, exige_chancelaria=True, provisorio=False):
    res = Resultado(arquivo=str(caminho), posto=posto_nome, inventario=inventario_nome)
    wb = openpyxl.load_workbook(caminho, data_only=True, read_only=True)

    e6 = _texto(wb["Inventário"]["E6"].value) if "Inventário" in wb.sheetnames else ""
    moeda = (moeda or MOEDAS.get(e6.upper()) or MOEDAS.get(e6) or "").upper()
    if not moeda:
        raise ErroImportacao(f"Moeda em E6 não reconhecida ('{e6}'). Informe --moeda.")
    res.moeda = moeda

    if "Configurações" in wb.sheetnames:  # sem a aba, usa a tabela de contas já cadastrada
        importar_contas(wb, res)
    contas = {c.codigo: c for c in Conta.objects.all()}
    contas_por_grupo = {c.grupo_antigo: c for c in contas.values() if c.grupo_antigo is not None}

    posto, _ = Posto.objects.get_or_create(nome=posto_nome, defaults={"exige_chancelaria": exige_chancelaria})
    inventario_nome = Inventario.nome_padrao(inventario_nome)
    inventario, criado = Inventario.objects.get_or_create(posto=posto, nome=inventario_nome,
                                                          defaults={"moeda": moeda, "provisorio": provisorio})
    if not criado and inventario.numeros.exists():
        raise ErroImportacao(f"O inventário {inventario} já tem números registrados. Importação cancelada.")
    if inventario.moeda != moeda:
        raise ErroImportacao(f"Inventário existente em {inventario.moeda}, planilha em {moeda}.")
    if provisorio and not inventario.provisorio:  # inventário vazio já cadastrado
        inventario.provisorio = True
        inventario.save()

    linhas = ler_linhas(wb)
    res.linhas_lidas = len(linhas)
    vistos = set()
    repetidos = {n for n, q in Counter(_inteiro(l["Número"]) for l in linhas).items() if n and q > 1}
    a_criar = []  # (linha, dados)
    vagos = []

    for linha in linhas:
        num = _inteiro(linha["Número"])
        if num is None or num <= 0:
            res.add("Número inválido", linha, f"valor '{linha['Número']}'", False)
            continue
        vistos.add(num)
        if num in repetidos:  # nenhuma das linhas é importada: a planilha deve ser corrigida
            res.add("Número repetido (nenhuma das linhas importada)", linha,
                    f"conta '{_texto(linha['Conta SIAFI'])}'", False)
            continue
        descricao = _texto(linha["Descrição"])

        if descricao.upper() in VAGOS:
            vagos.append(Numero(inventario=inventario, numero=num, observacao=f"Importado da planilha como '{descricao}'."))
            continue

        conta_txt = _texto(linha["Conta SIAFI"]).rstrip(".")
        conta = contas.get(conta_txt)
        if conta is None and inventario.terceiros:
            pass  # bens de terceiros: conta facultativa (manual, 6.2.2)
        elif conta is None:
            res.add("Sem conta SIAFI válida", linha, f"conta '{conta_txt or '(vazia)'}', grupo '{_texto(linha.get('Grupo antigo'))}'", False)
            continue
        grupo = _inteiro(linha.get("Grupo antigo"))
        if conta is not None and grupo is not None and contas_por_grupo.get(grupo) not in (None, conta):
            res.add("Grupo antigo não corresponde à conta", linha,
                    f"grupo {grupo} → {contas_por_grupo[grupo].codigo}, conta informada {conta.codigo}", True)

        if isinstance(linha["Data de incorporação"], str) and _data_texto(linha["Data de incorporação"]):
            res.add("Data de incorporação digitada como texto", linha,
                    f"'{linha['Data de incorporação']}' lida como {_data_texto(linha['Data de incorporação']):%d/%m/%Y}", True)
        dinc = _data(linha["Data de incorporação"])
        if dinc is None:
            res.add("Sem data de incorporação", linha, f"valor '{linha['Data de incorporação']}'", False)
            continue
        if not descricao:
            res.add("Sem descrição", linha, "importado com descrição vazia marcada", True)
            descricao = "(sem descrição na planilha)"

        daq = _data(linha["Data de aquisição"])
        original = None
        if daq:
            if daq < dinc:
                original = daq
            else:
                res.add("Data de aquisição não anterior à incorporação", linha,
                        f"aquisição {daq:%d/%m/%Y}, incorporação {dinc:%d/%m/%Y}; aquisição descartada", True)

        valor = _decimal(linha["Valor inicial"])
        if valor is None:
            res.add("Sem valor inicial", linha, f"valor '{linha['Valor inicial']}'", True)

        estado_txt = _texto(linha["Estado"])
        estado = ESTADOS.get(estado_txt.upper(), "")
        if estado_txt and not estado:
            res.add("Estado fora da lista", linha, f"'{estado_txt}' importado como vazio", True)

        dbx = _data(linha["Data de baixa"])
        exp_bx = _texto(linha["Expediente de baixa"])
        data_no_exp = linha["Expediente de baixa"] if isinstance(linha["Expediente de baixa"], (date, datetime)) else None
        if data_no_exp:  # data digitada na coluna do expediente: não é expediente
            exp_bx = ""
            if dbx is None:
                dbx = _data(data_no_exp)
                res.add("Data na coluna Expediente de baixa", linha,
                        f"{dbx:%d/%m/%Y} usada como data de baixa; baixa sem expediente", True)
            else:
                res.add("Data na coluna Expediente de baixa", linha,
                        f"{_data(data_no_exp):%d/%m/%Y} descartada (data de baixa {dbx:%d/%m/%Y}); baixa sem expediente", True)
        if linha["Data de baixa"] not in (None, "") and dbx is None:
            res.add("Data de baixa ilegível", linha, f"valor '{linha['Data de baixa']}'; importado sem baixa", True)
        if exp_bx and not dbx:
            res.add("Expediente de baixa sem data de baixa", linha, f"'{exp_bx}'; importado ativo", True)
        if not _texto(linha["Expediente de incorporação"]):
            res.add("Sem expediente de incorporação", linha, "importado; edição futura exigirá preencher", True)
        if dbx and not exp_bx:
            res.add("Baixa sem expediente", linha, f"baixa em {dbx:%d/%m/%Y}; importado; edição futura exigirá preencher", True)
        if dbx and dbx < dinc:
            res.add("Baixa anterior à incorporação", linha,
                    f"incorporação {dinc:%d/%m/%Y}, baixa {dbx:%d/%m/%Y}; importado como está", True)

        a_criar.append((num, conta, original, Vinculo(
            forma_incorporacao=Vinculo.Forma.NAO_INFORMADA, data_incorporacao=dinc,
            expediente_incorporacao=_texto(linha["Expediente de incorporação"])[:255],
            valor_inicial=valor, descricao=descricao, estado=estado,
            localizacao=_texto(linha["Localização"])[:255], responsavel=_texto(linha["Responsável"])[:255],
            unidade_responsavel=_texto(linha.get("Unidade responsável"))[:255],
            codigo_siads=_texto(linha.get("Código SIADS"))[:30],
            descricao_siads=_texto(linha.get("Descrição SIADS"))[:255],
            observacoes=_texto(linha["Observações"]),
            data_baixa=dbx, expediente_baixa=exp_bx[:255],
            motivo_baixa=Vinculo.Motivo.NAO_CLASSIFICADO if dbx else "",
        )))

    bens = bulk_create_with_history([Bem(conta=c, data_incorporacao_original=o) for _, c, o, _ in a_criar], Bem)
    numeros = bulk_create_with_history(
        [Numero(inventario=inventario, numero=n, bem=b) for (n, *_), b in zip(a_criar, bens)], Numero
    )
    vinculos = []
    for (_, _, _, v), b, n in zip(a_criar, bens, numeros):
        v.bem, v.numero = b, n
        vinculos.append(v)
    bulk_create_with_history(vinculos, Vinculo)
    bulk_create_with_history(vagos, Numero)
    res.bens_importados, res.vagos_importados = len(vinculos), len(vagos)

    registrados = set(inventario.numeros.values_list("numero", flat=True))
    maior = max(vistos) if vistos else 0
    buracos = sorted(set(range(1, maior + 1)) - registrados)
    nao_importados = sorted(n for n in vistos if n not in registrados)
    if buracos:
        sem_linha = sorted(set(buracos) - set(nao_importados))
        if sem_linha:
            fx = _faixas(sem_linha)
            res.add("Buraco na numeração (número ausente da planilha)", None,
                    f"{len(sem_linha)} números em {len(fx)} faixas: " + ", ".join(fx[:150]) + (" …" if len(fx) > 150 else ""), False)
        if nao_importados:
            res.add("Buraco na numeração (linha não importada)", None, ", ".join(_faixas(nao_importados)), False)
    return res


def relatorio_markdown(res):
    por_cat = defaultdict(list)
    for o in res.ocorrencias:
        por_cat[o.categoria].append(o)
    out = [
        f"# Importação – {res.posto} / {res.inventario}",
        "",
        f"- Arquivo: `{res.arquivo}`",
        f"- Moeda: {res.moeda}",
        f"- Linhas lidas: {res.linhas_lidas}",
        f"- Bens importados: {res.bens_importados}",
        f"- Números vagos importados: {res.vagos_importados}",
        f"- Contas criadas nesta importação: {res.contas_criadas}",
        "",
        "## Ocorrências por categoria",
        "",
        "| Categoria | Qtd | Linha importada? |",
        "|---|---:|---|",
    ]
    for cat, ocs in sorted(por_cat.items(), key=lambda kv: -len(kv[1])):
        imp = {o.importado for o in ocs}
        out.append(f"| {cat} | {len(ocs)} | {'sim' if imp == {True} else 'não' if imp == {False} else 'misto'} |")
    for cat, ocs in por_cat.items():
        out += ["", f"## {cat}", "", "| Nº | Descrição | Detalhe |", "|---:|---|---|"]
        for o in ocs[:200]:
            d = o.descricao.replace("|", "/")
            out.append(f"| {o.numero if o.numero is not None else ''} | {d} | {o.detalhe.replace('|', '/')} |")
        if len(ocs) > 200:
            out.append(f"| | | … mais {len(ocs) - 200} (ver CSV) |")
    return "\n".join(out) + "\n"


class _Desfazer(Exception):
    def __init__(self, resultado):
        self.resultado = resultado


def simular(*args, **kwargs):
    """Executa a importação e desfaz tudo ao final. Devolve o Resultado, como se tivesse sido gravada."""
    try:
        with transaction.atomic():
            raise _Desfazer(importar(*args, **kwargs))
    except _Desfazer as d:
        return d.resultado


def registrar(res, arquivo, usuario=None):
    """Guarda o resumo e as ocorrências da importação junto do inventário."""
    from ..models import ImportacaoPlanilha
    inv = Inventario.objects.get(posto__nome=res.posto, nome=Inventario.nome_padrao(res.inventario))
    return ImportacaoPlanilha.objects.update_or_create(inventario=inv, defaults=dict(
        arquivo=str(arquivo)[:255], usuario=usuario, linhas_lidas=res.linhas_lidas,
        bens_importados=res.bens_importados, vagos_importados=res.vagos_importados,
        contas_criadas=res.contas_criadas,
        ocorrencias=[{"categoria": o.categoria, "numero": None if o.numero is None else str(o.numero),
                      "descricao": o.descricao, "detalhe": o.detalhe, "importado": o.importado}
                     for o in res.ocorrencias]))[0]
