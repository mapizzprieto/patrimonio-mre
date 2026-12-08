# Pendências

Itens identificados e não implementados. A implementação de cada item depende de definição das regras pela CPAT.

## Funcionalidades

- Busca restrita a inventários, posto ou continente.
- Coleta sem conexão (inventário físico em local sem rede).
- Resultado "encontrado incompleto" na verificação, para conjuntos com peças faltantes.
- Despacho da CPAT vinculado a cada movimentação.
- Registro do saldo SIAFI por conta, para conciliação no próprio sistema.
- Registro, em observações, dos bens não encontrados após a conclusão de todas as passagens do inventário físico.
- Consulta da situação dos bens em data passada; filtro de bens sem local.
- PDF do relatório anual da unidade (SERE).
- Adequação das telas ao celular.

## Regras a revisar

- Bens de terceiros: tratamento próprio, sem as restrições herdadas da planilha.
- Conjuntos: composição estruturada (peças como registros próprios; itens idênticos controlados por quantidade, como cadeiras). Requer conversão das planilhas.
- Conjuntos: aprimorar a marcação automática na importação a partir das avaliações feitas na aba Problemas.
- Conjuntos: sugestão do total de peças também para as formas "(N PEÇAS)", "DE N PEÇAS" e "COMPOSTO DE N PEÇAS".
- Padronização de descrições; número de série em campo próprio.
- Inventário físico anual da SERE, itens pendentes de confirmação: um relatório por unidade por ano; tratamento dos itens não marcados em sala conferida; intervalo de 7 dias para "encontrado em dois lugares".

## Fora do escopo atual

Previstos no manual, sem implementação decidida: motivo da baixa; reavaliação de bens; desmembramento; classificação do bem inservível (ocioso, recuperável, antieconômico, irrecuperável).

## Integrações em avaliação

- Acervo histórico e artístico: relação com o Tainacan, utilizado pela Coordenação-Geral de Patrimônio Histórico (CGPH). Decisão após avaliação do protótipo pela CGPH.
- Etiquetas: impressão por impressora de etiquetas, a ser adquirida.
