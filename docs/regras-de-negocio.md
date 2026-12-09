# Regras de negócio

Regras definidas pela CPAT durante o desenvolvimento do protótipo. "Manual" designa o Manual de Patrimônio e Inventário, versão 2022. Entre parênteses, o módulo que implementa cada regra.

## Papel da CPAT

- A CPAT orienta; não autoriza. O posto realiza as movimentações e as comunica à CPAT por expediente, vinculado à movimentação no sistema. A CPAT despacha no mesmo expediente, dando ciência e indicando eventuais incorreções ou pendências (por exemplo, na baixa de bem irrecuperável, a justificativa e o termo de descarte). O descumprimento é matéria de auditoria.
- A CPAT pode alterar qualquer campo de qualquer bem, inclusive durante as verificações.

## Alteração de dados

- Alteração livre, sem expediente: localização, estado, responsável e observações.
- Demais campos: o manual exige expediente que descreva a situação anterior e a alteração. O sistema não impõe essa exigência, à semelhança das planilhas.
- Bem não encontrado permanece ativo até a baixa formal. O manual (3.4.3) exige o registro em observações, com a data do levantamento; o registro é feito após a conclusão do inventário, pois a verificação física ocorre em várias passagens, cada uma ajustando a anterior. Durante a verificação, o registro é facultativo.
- Estados de conservação, conforme o manual (9.1): Bom, Regular, Péssimo e Inservível. O estado "Ruim" das planilhas é convertido em "Péssimo".
- A baixa é permitida para qualquer bem. A declaração de inservibilidade e sua classificação (ocioso, recuperável, antieconômico, irrecuperável), exigidas pela legislação, constam do expediente que informa a movimentação; o sistema não as controla nem registra o motivo da baixa.
- A CPAT pode alterar ou eliminar qualquer registro. Registro feito por equívoco (manual, 2.9) é eliminado pela CPAT: o número fica vago, salvo se for o último do inventário, caso em que é liberado.
- Bem encontrado sem registro: a incorporação constitui processo distinto da verificação.

## Números e vínculos (`services.py`)

- O número de registro pertence ao inventário e não é reatribuído a outro bem. Número sem bem é número vago e pode ser utilizado em incorporação, com menção no expediente.
- Transferência entre inventários do mesmo posto (manual, 10.8): incorporação no destino e baixa na origem, simultâneas, com mesma data e expediente. O bem é o mesmo; o vínculo é novo.
- Transferência entre postos (manual, 10.7), em duas etapas, com expediente de referência:
  - envio: a origem indica o posto de destino, a data e o expediente de referência; o bem permanece ativo na origem, com a anotação "Item em trânsito para {posto} desde {data}, conforme expediente {nº}";
  - chegada: o posto de destino escolhe o inventário, informa a data de chegada e o valor inicial na sua moeda (não há conversão automática) e confirma; o sistema incorpora no destino, baixa na origem e registra as anotações dos itens 10.7.3.3 e 10.7.4.4;
  - origem e destino podem cancelar o trânsito, com retirada da anotação;
  - bem em trânsito não pode ser alterado (edição, baixa, baixa parcial, transferência, eliminação de registro). As verificações registram a leitura, sem aplicar correções, e as atualizações em massa o ignoram. Qualquer alteração depende da conclusão da transferência (no destino) ou do cancelamento do trânsito (na origem);
  - sem envio registrado, o destino pode receber diretamente o bem ativo de outro inventário.
- Em todas as transferências, a data de aquisição é preservada.
- Reincorporação: novo vínculo no mesmo número e no mesmo bem.

## Baixa parcial (`services.py`)

- Conjuntos (faqueiros, aparelhos de jantar, cristais) são registrados como item único, com as peças discriminadas na descrição. A perda de peças é registrada por baixa parcial, com correção da descrição e do valor.
- Só admitem baixa parcial os bens marcados como conjunto de peças. A marcação é feita pelo operador na incorporação; depois, apenas a CPAT a altera (ficha do bem → Editar).
- Bens importados das planilhas: marcados automaticamente apenas quando a descrição contém "COM N PEÇAS" ou quando já houve baixa parcial; os demais ficam "não avaliados". Os não avaliados cuja descrição sugere conjunto (faqueiro, serviço de, jogo de, peças etc.) aparecem na aba Problemas, onde o operador ou a CPAT os avalia.
- Valor baixado pro rata: todas as peças têm o mesmo valor (valor ÷ total de peças × peças baixadas), conforme o manual.
- Contabilmente, trata-se de reavaliação, não de baixa.

## Verificações (`verificacao.py`)

- Verificação parcial: cada leitura corrige de imediato local, estado, responsável e observações. As ações "desfazer", "não confere" e "etiqueta de outro inventário" revertem a correção. Não há lista de bens não encontrados.
- Inventário físico (postos): coleta por sala; as correções são aplicadas ao cadastro após o encerramento e a assinatura do relatório.
- A CPAT pode editar qualquer bem a partir das listas da verificação; o histórico registra a origem da correção.

## SERE: unidades e carga (`unidades.py`)

- Aplicável apenas ao inventário "SERE – Inventário Geral" (opção "usa unidades").
- 194 unidades, identificadas pela sigla (`dados/unidades_sere.csv`). Subunidades de mesma sigla correspondem à mesma unidade; "MRE" equivale a G; escritórios regionais não são incluídos. O superior hierárquico serve apenas à organização da tela.
- Cada bem tem unidade responsável (carga). A responsabilidade individual (por exemplo, tokens) é registrada à parte; a alteração do local não altera a carga.
- Cada sala tem unidade responsável (padrão: CPAT). A carga é alterada somente pela CPAT; ao alterar o local de um bem, o sistema propõe a unidade da nova sala.
- Na verificação parcial da SERE, a correção do local transfere a carga para a unidade da sala.

## SERE: inventário físico anual (`campanha.py`)

- A CPAT abre a campanha anual; cada unidade realiza o próprio inventário (perfil inventariante).
- Métodos, definidos pela CPAT por unidade (padrão: sem lista):
  - sem lista: leitura do número, exibição do cadastro e confirmação ("confere" / "não confere");
  - com lista: marcação de encontrado / não encontrado e inclusão de bens não listados.
- Itens sem etiqueta são descritos; cada sala é marcada como conferida.
- Envio pelo chefe da unidade e por supervisor. Bens registrados em salas conferidas e não lidos são considerados não encontrados; salas não conferidas não geram negativas.
- A CPAT devolve (com motivo) ou processa o relatório. Os dados são aplicados ao cadastro apenas no processamento.
- Regras de colisão, para processamento em qualquer ordem:
  1. Observação positiva posterior à última aplicada: atualiza local, carga, estado e responsável; remove a marcação "não localizado".
  2. Observação positiva anterior: apenas registro.
  3. Observação negativa: marca "não localizado" somente se o bem permanece registrado na sala e não há observação posterior.
  4. Campos editados no sistema após a data da observação não são sobrescritos.
  5. Dependem de decisão da CPAT: "não confere"; mesmo número em salas de relatórios distintos com intervalo de até 7 dias; números inexistentes, vagos ou baixados; itens sem etiqueta.
- Pendentes de confirmação: um relatório por unidade por ano, com correção por devolução; no método com lista, itens não marcados em sala conferida considerados não encontrados; intervalo de 7 dias para "encontrado em dois lugares".

## Contabilidade (`contabilidade.py`)

- Planilha e SIAFI são complementares: o SIAFI registra o total por conta; a planilha, os bens. Os valores devem coincidir (conciliação). O sistema não acessa o SIAFI.
- Posto siafizado: contabilidade própria, pela soma de todos os seus inventários, por conta. Saldo da conta: soma do valor inicial dos bens ativos. Conta de depreciação associada: depreciação acumulada dos bens ativos.
- Posto não siafizado: contabilidade a cargo do EFNY, pela soma dos bens de todos os postos não siafizados, por conta. Esses inventários são sempre em USD. O relatório "EFNY - Não Siafizados" e a contabilidade de cada posto não siafizado são restritos aos perfis EFNY e CPAT.
- Bens de terceiros (inventário de nome padronizado): bens que se encontram no posto e não pertencem à União (por exemplo, obra de arte de servidor, impressoras objeto de contrato de locação). Não são registrados no SIAFI nem integram as somas. Conta e valor são facultativos (manual, 6.2.2). A passagem de um bem de terceiros para o patrimônio é feita por baixa e nova incorporação, com o valor de mercado (manual, 6.7).
- Valor residual e vida útil por conta, conforme a aba "Configurações" da planilha de patrimônio.
- Depreciação:
  - termo inicial: data de aquisição (primeira incorporação em inventário do MRE; o valor inicial é o dessa data) ou, na sua falta, data de incorporação;
  - a primeira parcela mensal é acumulada no último dia do primeiro mês completo (incorporação em 07/12/2026 ou 01/01/2027: primeira parcela em 31/01/2027; incorporação em 02/01/2027: em 28/02/2027);
  - depreciação acumulada = (valor − valor × residual) ÷ vida útil × meses, truncada nas casas decimais da moeda, por bem, limitada à vida útil;
  - datas de incorporação 01/01/1900 e 01/01/1950: convenção adotada nas planilhas para "data de incorporação desconhecida". São usadas como as demais datas, sem regra especial de depreciação; em consequência, esses bens aparecem integralmente depreciados, salvo nas contas sem depreciação (como a 123110406).
- Transferência entre inventários do mesmo posto não produz efeito contábil: valor inicial e depreciação acompanham o bem, mantida a data de aquisição.
- Baixa parcial reduz o valor da conta e a depreciação associada a partir da sua data.
- Os relatórios apresentam os saldos inicial e final do período e as movimentações que explicam a variação.

## Importação das planilhas (`importacao/planilha.py`)

- Linhas com conta "indefinido" ou "rel. carga" não são importadas e constam do relatório de ocorrências.
- Números repetidos: nenhuma das linhas com o mesmo número é importada; todas constam do relatório de ocorrências, para correção na planilha. Nas planilhas analisadas, as linhas repetidas correspondem a bens diferentes.
- Inconsistências não impeditivas (baixa sem expediente, datas incoerentes) são importadas como estão e constam do relatório. Estado fora da lista é importado em branco.
- Datas digitadas como texto com ano de dois dígitos ("25-ago-26"): século XXI, salvo se o resultado for ano futuro, caso em que se adota o século XX ("10-mai-85" → 1985).
- Correções de texto: remoção de "_x000D_" (quebra de linha gravada como texto) e restauração de acentos substituídos por letras gregas em planilhas salvas em sistema configurado em grego.
- Importação pelo sistema: exclusiva da CPAT, um inventário por planilha. O sistema simula a importação, sem gravar, e apresenta o resumo e as ocorrências; a gravação depende de confirmação. A planilha enviada não é guardada; o resumo e as ocorrências ficam registrados junto do inventário.
- Inventário importado fica provisório: nenhuma operação é admitida, inclusive pela CPAT. Enquanto provisório, a CPAT pode apagá-lo, com todos os registros da importação, para nova importação. A CPAT o libera manualmente; liberado, não pode mais ser apagado.
- Conta inexistente na tabela, lida da aba "Configurações", é criada com os parâmetros de depreciação padrão (10%, 120 meses) e consta das ocorrências, para conferência.
- Não se importa planilha em inventário que já tenha números registrados.

## Pendências

Ver [`pendencias.md`](pendencias.md). Fundamentação das regras: [`decisoes.md`](decisoes.md).
