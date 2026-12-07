# Regras de negócio e decisões

Regras definidas com a área de patrimônio durante o desenvolvimento do protótipo. Quando o código implementa uma regra, o módulo está indicado entre parênteses.

## Papel da CPAT

- **A CPAT orienta, mas não autoriza.** O posto faz as movimentações e informa a CPAT por expediente; o expediente fica vinculado à movimentação no sistema. A CPAT despacha no mesmo expediente dando ciência e orientando o que está certo, errado ou faltando (ex.: na baixa de bem irrecuperável, a justificativa e o termo de descarte). O que o posto não cumprir fica para auditoria. A distinção entre "dar ciência" e "autorizar" é essencial.
- A CPAT pode alterar qualquer campo de qualquer bem, inclusive durante as verificações.

## Alteração de dados

- Livres, sem expediente: localização, estado, responsável e observações.
- Os demais campos, pelo manual, exigem expediente descrevendo como era e o que mudou. As planilhas não verificavam isso, e o sistema por enquanto também não bloqueia.
- Bem não encontrado continua ativo até a baixa formal. Registrar algo em observações é facultativo.
- Bem encontrado sem registro: a incorporação é um processo separado da verificação.

## Números e vínculos (`services.py`)

- O número de registro é do inventário e nunca é reaproveitado para outro bem. Número sem bem é "vago" e pode ser usado numa incorporação (o uso deve constar do expediente).
- Transferência: o bem é incorporado no destino e baixado na origem com a mesma data e expediente. O bem é o mesmo; o vínculo é novo.
- Reincorporação: vínculo novo no mesmo número e no mesmo bem.

## Baixa parcial (`services.py`)

- Conjuntos (faqueiros, aparelhos de jantar, cristais) são registrados como um item só, com as peças na descrição. Quando peças são perdidas ou quebradas, faz-se a baixa parcial: corrige-se a descrição e o valor.
- Valor baixado pro rata: todas as peças valem o mesmo (valor ÷ total de peças × peças baixadas), como manda o manual.
- Contabilmente é uma reavaliação, não uma baixa.
- Futuro: bens com quantidade ou composição estruturada (lista de peças), o que também permitiria controlar por contagem itens idênticos que circulam muito (ex.: dezenas de cadeiras iguais). Exige converter as planilhas.

## Verificações (`verificacao.py`)

- **Verificação parcial:** cada leitura corrige na hora local, estado, responsável e observações. "Desfazer", "não confere" e "etiqueta de outro inventário" revertem a correção. Não há lista de não encontrados.
- **Inventário físico (postos):** coleta por sala; as correções só entram no cadastro ao "Aplicar resultados", depois do encerramento e do relatório assinado.
- Na coleta, as observações do bem lido podem ser alteradas ou acrescentadas.
- Nas listas da verificação, a CPAT pode abrir a edição completa de cada bem; o histórico registra que a correção veio da verificação.

## SERE: unidades e carga (`unidades.py`)

- Só no inventário "SERE – Inventário Geral" (opção "usa unidades"). Nos postos, nada disso aparece.
- 194 unidades, identificadas pela sigla (`dados/unidades_sere.csv`). Subunidades de mesma sigla são a mesma unidade; "MRE" equivale a G; escritórios regionais ficam de fora. O superior hierárquico serve só para organizar a tela.
- Cada bem tem uma unidade responsável (carga). Responsabilidade individual (ex.: tokens) é marcada à parte, e mudar o local não muda a carga.
- Toda sala tem uma unidade responsável (padrão: CPAT). A carga muda só por ação da CPAT; ao mudar o local de um bem, o sistema propõe a unidade da nova sala.
- Na verificação parcial da SERE, ao corrigir o local, a carga acompanha a sala.

## SERE: inventário físico anual (`campanha.py`)

- A CPAT abre a campanha do ano; cada unidade faz o seu (perfil "inventariante").
- Dois métodos, escolhidos pela CPAT por unidade (padrão: sem lista):
  - *sem lista*: o inventariante lê o número, vê o cadastro e confirma ("confere" / "não confere");
  - *com lista*: marca encontrado / não encontrado e acrescenta bens fora da lista.
- Itens sem etiqueta são descritos; cada sala é marcada como conferida.
- Envio pelo chefe da unidade e um supervisor. Bens registrados em salas conferidas e não lidos viram "não encontrados"; salas não conferidas não geram negativas.
- A CPAT devolve (com motivo) ou processa o relatório. Os dados só entram no cadastro no processamento.
- Regras de colisão, para relatórios processados em qualquer ordem:
  1. Observação positiva mais recente que a última aplicada: atualiza local, carga, estado e responsável e limpa "não localizado".
  2. Positiva mais antiga: só fica registrada.
  3. Negativa: marca "não localizado" só se o bem continua registrado na sala e não houve observação posterior.
  4. Campos editados no sistema depois da data da observação não são sobrescritos.
  5. Ficam para decisão da CPAT: "não confere"; mesmo número em duas salas de relatórios diferentes com até 7 dias de diferença; números inexistentes, vagos ou baixados; itens sem etiqueta (com sugestão entre os não localizados).
- Escolhas ainda a confirmar: um relatório por unidade por ano (correção por devolução); no método com lista, itens sem marcação numa sala conferida viram "não encontrado"; janela de 7 dias para "encontrado em dois lugares".

## Contabilidade (`contabilidade.py`)

- Planilha e SIAFI se complementam: o SIAFI tem o total por conta; a planilha, os bens. Os dois devem coincidir (conciliação). O sistema não acessa o SIAFI.
- **Posto siafizado:** faz a própria contabilidade, somando todos os seus inventários, por conta. Saldo da conta = soma do valor inicial dos bens ativos. Cada conta tem uma conta de depreciação associada = depreciação acumulada dos bens ativos.
- **Posto não siafizado:** a contabilidade é feita pelo EFNY, somando os bens de todos os postos não siafizados, por conta. Esses inventários são sempre em USD. O relatório ("EFNY - Não Siafizados") e a contabilidade de cada posto não siafizado só são visíveis para quem tem o perfil EFNY e para a CPAT.
- **Bens de terceiros** (inventário com esse nome padronizado): bens que estão no posto mas não são da União (ex.: obra de arte de um funcionário, impressoras de contrato de locação). Não entram no SIAFI nem nas somas.
- Valor residual e vida útil por conta, iguais aos da aba "Configurações" da planilha de patrimônio.
- **Depreciação:**
  - conta a partir da data de aquisição (primeira incorporação em qualquer inventário do MRE; o valor inicial é o valor nessa data) ou, se ela estiver vazia, da data de incorporação;
  - a primeira parcela mensal entra no último dia do primeiro mês completo: um bem incorporado em 07/12/2026 ou em 01/01/2027 acumula a primeira parcela em 31/01/2027; incorporado em 02/01/2027, em 28/02/2027;
  - depreciação acumulada = (valor − valor × residual) ÷ vida útil × meses, truncada nas casas decimais da moeda, bem a bem, limitada à vida útil.
- Transferência entre inventários do mesmo posto não muda nada contabilmente: valor inicial e depreciação seguem com o bem (o destino mantém a data de aquisição).
- Baixa parcial reduz o valor da conta e a depreciação associada a partir da sua data; os meses anteriores mostram o valor de então.
- Os relatórios mostram o saldo no início e no fim do período e as movimentações que explicam a diferença (incorporações, transferências, baixas, baixas parciais e depreciação do período).

## Importação das planilhas (`importacao/planilha.py`)

- Linhas com conta "indefinido" ou "rel. carga" (relação de carga) não são importadas e aparecem no relatório de ocorrências.
- Números repetidos: só a primeira ocorrência é importada.
- Inconsistências que não impedem a importação (baixa sem expediente, datas trocadas) entram como estão e ficam no relatório. Estado fora da lista entra vazio.
- Defeitos de texto corrigidos na importação: "_x000D_" (quebra de linha do Windows gravada como texto) e acentos trocados por letras gregas em planilhas salvas em Windows configurado em grego ("INSERVΝVEL" → "INSERVÍVEL").

## Pendências e ideias

- Coleta sem conexão, para postos com internet ruim.
- Resultado "encontrado incompleto" na verificação (conjuntos com peças faltando).
- Despacho da CPAT ligado a cada movimentação (dar ciência e orientar).
- Registro manual do saldo SIAFI por conta, para mostrar a diferença na conciliação.
- Busca de bens restrita a alguns inventários, a um posto ou a um continente.
- Descrições padronizadas e número de série em campo próprio.
- PDF do relatório anual da unidade (SERE).
- Interface no celular: tabelas largas viram cartões; opções da coleta recolhidas.
