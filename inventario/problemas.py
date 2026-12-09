"""Aba "Problemas" do inventário: verificações calculadas sobre os dados atuais.

Cada verificação devolve um Problema. As que dizem respeito a bens têm um queryset de vínculos; nesse caso a
lista do inventário aceita ?problema=<chave> para mostrar exatamente esses bens (e permitir edição ou baixa
em lote a partir dali). Cálculo sempre sobre o estado atual: corrigir um bem faz o problema diminuir.
"""
from dataclasses import dataclass, field
from datetime import date

from django.db.models import F, Q

from .models import Vinculo

ERRO, ATENCAO, INFO = "erro", "atencao", "info"
ROTULO_GRAVIDADE = {ERRO: "Erro", ATENCAO: "Atenção", INFO: "Informação"}


@dataclass
class Problema:
    chave: str
    titulo: str
    gravidade: str
    explicacao: str
    acao: str = ""
    total: int = 0
    vinculos: object = None          # queryset, quando o problema é um conjunto de bens
    detalhes: list = field(default_factory=list)  # textos, quando não é (ex.: faixas de números)
    link: str = ""                   # para outras telas (ex.: Locais)
    faixas: list = field(default_factory=list)    # buracos na numeração (ação: registrar como vagos)

    @property
    def rotulo_gravidade(self):
        return ROTULO_GRAVIDADE[self.gravidade]


def _faixas(nums):
    nums = sorted(nums)
    out, ini = [], None
    for i, n in enumerate(nums):
        ini = n if ini is None else ini
        if i + 1 == len(nums) or nums[i + 1] != n + 1:
            out.append((ini, n))
            ini = None
    return out


def numeros_atipicos(numeros):
    """Números muito acima da sequência principal: tudo o que vem depois do primeiro salto da numeração
    maior que o total de números (e maior que 1.000), desde que esse resto seja menos de 1% do total."""
    ns = sorted(numeros)
    if len(ns) < 10:
        return []
    limite = max(1000, len(ns))
    for i in range(1, len(ns)):
        if ns[i] - ns[i - 1] > limite and len(ns) - i <= max(1, len(ns) // 100):
            return ns[i:]
    return []


def _base(inv):
    return Vinculo.objects.filter(numero__inventario=inv)


def _ativos(inv):
    hoje = date.today()
    return _base(inv).filter(data_incorporacao__lte=hoje).filter(Q(data_baixa__isnull=True) | Q(data_baixa__gt=hoje))


# termos que costumam indicar conjunto de peças; a lista é só para revisão, nada é marcado automaticamente
TERMOS_CONJUNTO = ["faqueiro", "baixela", "talheres", "servico de", "jogo de", "conjunto", "pecas",
                   "aparelho de jantar", "aparelho de cha", "aparelho de cafe", "aparelho de cristal"]


def candidatos_conjunto(inv):
    from functools import reduce
    termos = reduce(lambda a, b: a | b, [Q(descricao__semacento=t) for t in TERMOS_CONJUNTO])
    return _ativos(inv).filter(bem__conjunto__isnull=True).filter(termos).exclude(transitos__situacao="em_transito")


def consultas(inv):
    """{chave: (queryset de vínculos)} — usado também pelo filtro ?problema= da lista do inventário."""
    numeros = list(inv.numeros.values_list("numero", flat=True))
    atipicos = numeros_atipicos(numeros)
    ano_recente = date.today().year - 10
    return {
        "numeros_atipicos": _base(inv).filter(numero__numero__in=atipicos) if atipicos else Vinculo.objects.none(),
        "inserviveis_ativos": _ativos(inv).filter(estado=Vinculo.Estado.INSERVIVEL),
        "baixa_antes_incorporacao": _base(inv).filter(data_baixa__isnull=False,
                                                     data_baixa__lt=F("data_incorporacao")),
        "expediente_baixa_sem_data": _base(inv).filter(data_baixa__isnull=True).exclude(expediente_baixa=""),
        "sem_expediente_recente": _base(inv).filter(expediente_incorporacao="",
                                                    data_incorporacao__year__gte=ano_recente),
        "baixa_sem_expediente_recente": _base(inv).filter(data_baixa__isnull=False, expediente_baixa="",
                                                          data_baixa__year__gte=ano_recente),
        "sem_valor": _ativos(inv).filter(valor_inicial__isnull=True),
        "sem_descricao": _base(inv).filter(Q(descricao="") | Q(descricao="(sem descrição na planilha)")),
        "sem_estado": _ativos(inv).filter(estado=""),
        "sem_local": _ativos(inv).filter(local__isnull=True),
        "transferencias_nao_ligadas": _base(inv).filter(
            forma_incorporacao=Vinculo.Forma.NAO_INFORMADA, observacoes__icontains="transferi"),
        "sem_expediente_antigo": _base(inv).filter(expediente_incorporacao="", data_incorporacao__year__lt=ano_recente),
        "conjuntos_a_avaliar": candidatos_conjunto(inv),
        **({
            "nao_localizados": _ativos(inv).filter(nao_localizado_desde__isnull=False),
            "sem_unidade": _ativos(inv).filter(unidade__isnull=True),
            "carga_fora_da_sala": _ativos(inv).filter(responsabilidade_individual=False, unidade__isnull=False,
                                                      local__unidade__isnull=False).exclude(unidade=F("local__unidade")),
        } if inv.usa_unidades else {}),
    }


def listar(inv):
    """Todas as verificações do inventário, das mais graves às informativas. Só as que têm ocorrências."""
    q = consultas(inv)
    numeros = list(inv.numeros.values_list("numero", flat=True))
    atipicos = numeros_atipicos(numeros)
    ano_recente = date.today().year - 10
    probs = []

    def add(chave, titulo, gravidade, explicacao, acao="", **kw):
        p = Problema(chave, titulo, gravidade, explicacao, acao, **kw)
        if p.vinculos is not None:
            p.total = p.vinculos.count()
        if p.total:
            probs.append(p)

    add("numeros_atipicos", "Números de patrimônio atípicos", ERRO,
        f"Números muito acima da sequência principal do inventário (que vai até {max(set(numeros) - set(atipicos), default=0)}). "
        "Costumam ser erro de digitação ou numeração de outro sistema, e empurram o 'próximo número livre' para cima.",
        "Conferir a etiqueta física de cada bem e corrigir o número (correção a ser tratada com a CPAT).",
        vinculos=q["numeros_atipicos"])

    principais = sorted(set(numeros) - set(atipicos))
    registrados = set(principais)
    faltando = [n for n in range(1, (principais[-1] if principais else 0) + 1) if n not in registrados]
    fx = _faixas(faltando)
    add("buracos", "Buracos na numeração", ATENCAO,
        "Números que não pertencem a nenhum bem nem estão registrados como vagos. Pela regra do inventário, a "
        "numeração deve ser contínua; cada buraco precisa ser explicado (número vago, linha perdida, erro de digitação).",
        "Se a falha for conhecida (plaquetas puladas, por exemplo), registrar a faixa como números vagos.",
        total=len(faltando), faixas=[(a, b, b - a + 1) for a, b in fx[:300]],
        detalhes=[f"… e mais {len(fx) - 300} faixas"] if len(fx) > 300 else [])

    add("inserviveis_ativos", "Bens inservíveis ainda ativos", ATENCAO,
        "Bens marcados como inservíveis que continuam no inventário. Normalmente são candidatos a baixa.",
        "Abrir a lista filtrada e, quando a destinação estiver definida, usar 'Baixar todos deste filtro'.",
        vinculos=q["inserviveis_ativos"])
    if inv.usa_unidades:
        add("nao_localizados", "Bens não localizados no inventário físico", ATENCAO,
            "Bens que deveriam estar numa sala conferida no inventário físico anual e não foram encontrados, "
            "sem observação posterior que diga onde estão.",
            "Investigar; quando o bem aparecer em outro relatório, o processamento limpa a marcação.",
            vinculos=q["nao_localizados"])
        add("sem_unidade", "Bens ativos sem unidade responsável", ATENCAO,
            "Bens sem carga patrimonial atribuída a uma unidade.",
            "Completar o de-para da carga inicial em Unidades, ou atribuir a unidade na ficha do bem.",
            vinculos=q["sem_unidade"], link="unidades")
        add("carga_fora_da_sala", "Carga diferente da unidade da sala", INFO,
            "Bens cuja unidade responsável não é a unidade responsável pela sala onde estão registrados "
            "(exceto os de responsabilidade individual). Pode ser legítimo (ex.: bem guardado em depósito de outra "
            "unidade) ou sinal de bem levado sem transferência.",
            "Conferir caso a caso; ajustar a carga ou o local na ficha do bem.", vinculos=q["carga_fora_da_sala"])
    add("baixa_antes_incorporacao", "Baixa anterior à incorporação", ERRO,
        "A data de baixa é anterior à data de incorporação no inventário — uma das duas está errada.",
        "Corrigir a data na ficha do bem.", vinculos=q["baixa_antes_incorporacao"])
    add("expediente_baixa_sem_data", "Expediente de baixa sem data de baixa", ATENCAO,
        "Há expediente de baixa registrado, mas o bem consta como ativo. Pode ser uma baixa em andamento "
        "(expediente já enviado, baixa ainda não efetivada), uma baixa já ocorrida sem a data, ou um "
        "preenchimento por engano.",
        "Acompanhar; quando a baixa se concretizar, registrar a data (ficha do bem → Editar).",
        vinculos=q["expediente_baixa_sem_data"])
    add("sem_expediente_recente", f"Incorporações sem expediente desde {ano_recente}", ATENCAO,
        "Toda incorporação exige expediente. Em registros recentes, a falta indica falha de registro e não "
        "perda histórica.", "Localizar o expediente e preenchê-lo (ficha do bem → Editar).",
        vinculos=q["sem_expediente_recente"])
    add("baixa_sem_expediente_recente", f"Baixas sem expediente desde {ano_recente}", ATENCAO,
        "Toda baixa exige expediente. Em baixas recentes, a falta indica falha de registro.",
        "Localizar o expediente e preenchê-lo (ficha do bem → Editar).", vinculos=q["baixa_sem_expediente_recente"])
    add("sem_valor", "Bens ativos sem valor inicial", ATENCAO,
        "Sem valor inicial o bem não entra corretamente no registro contábil.",
        "Levantar o valor (nota fiscal, valor do inventário de origem) e preencher.", vinculos=q["sem_valor"])
    add("sem_descricao", "Bens sem descrição", ATENCAO,
        "O registro não descreve o bem, o que impede conferi-lo fisicamente.",
        "Descrever o bem (ficha → Editar), se possível durante uma verificação.", vinculos=q["sem_descricao"])
    add("sem_estado", "Bens ativos sem estado informado", INFO,
        "Estado não informado (vazio ou 'ND' nas planilhas).",
        "Informar o estado na próxima verificação parcial ou inventário físico.", vinculos=q["sem_estado"])
    pendentes = [t for t in _textos_sem_depara(inv)]
    add("sem_local", "Bens ativos sem local estruturado", INFO,
        "Bens sem prédio/andar/sala. "
        + (f"Há {len(pendentes)} texto(s) de localização das planilhas ainda sem de-para." if pendentes else
           "Todos os textos das planilhas já têm de-para; os restantes não tinham localização."),
        "Completar o de-para em Locais e aplicá-lo, ou registrar o local numa verificação.",
        vinculos=q["sem_local"], link="locais")
    add("transferencias_nao_ligadas", "Possíveis transferências não ligadas", INFO,
        "Bens vindos das planilhas cujas observações mencionam transferência, mas que não estão ligados ao "
        "registro no outro inventário. A trajetória do bem fica incompleta.",
        "Por ora, informativo; a ligação entre registros de inventários diferentes será uma ferramenta própria.",
        vinculos=q["transferencias_nao_ligadas"])
    add("conjuntos_a_avaliar", "Possíveis conjuntos de peças a avaliar", INFO,
        "Bens vindos das planilhas cuja descrição sugere um conjunto (faqueiro, serviço de, jogo de, peças...). "
        "Só os bens marcados como conjunto admitem baixa parcial. Nada é marcado automaticamente.",
        "Selecionar os bens e indicar se são ou não conjuntos; os avaliados saem da lista. A CPAT pode alterar a "
        "avaliação depois, na ficha do bem → Editar.",
        vinculos=q["conjuntos_a_avaliar"], link="conjuntos")
    add("sem_expediente_antigo", f"Incorporações sem expediente antes de {ano_recente}", INFO,
        "Registros antigos sem expediente — em geral informação perdida ao longo do tempo.", "",
        vinculos=q["sem_expediente_antigo"])

    ordem = {ERRO: 0, ATENCAO: 1, INFO: 2}
    probs.sort(key=lambda p: ordem[p.gravidade])
    return probs


def _textos_sem_depara(inv):
    from .locais import _chave, mapas
    mapeados = set(mapas(inv))
    textos = (_base(inv).exclude(localizacao="").filter(local__isnull=True)
              .order_by().values_list("localizacao", flat=True).distinct())
    return sorted({t for t in textos if _chave(t) not in mapeados})
