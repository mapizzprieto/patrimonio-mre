# Decisões

Registro das escolhas feitas entre alternativas durante o desenvolvimento do protótipo, com a respectiva fundamentação. As regras resultantes constam de `regras-de-negocio.md`; este documento explica por que foram adotadas e o que foi descartado. A data de cada alteração pode ser obtida no histórico do repositório.

Decisões de domínio tomadas pela CPAT; decisões técnicas, pela equipe de desenvolvimento do protótipo.

## Domínio

### Papel da CPAT
- **Decisão:** o sistema não tem fluxo de autorização. O posto realiza a movimentação e informa o expediente de comunicação à CPAT.
- **Fundamento:** a CPAT orienta, não autoriza. Incorreções são apontadas no despacho do expediente e tratadas em auditoria.
- **Descartado:** aprovação prévia pela CPAT no sistema.

### Expediente para alteração de campos
- **Decisão:** o sistema não exige expediente para alterar campos além de localização, estado, responsável e observações.
- **Fundamento:** o manual exige o expediente, mas as planilhas nunca o impuseram; impô-lo no sistema impediria correções correntes. O histórico registra autor e data de toda alteração.

### Bens não encontrados
- **Decisão:** permanecem ativos até a baixa formal; o registro em observações é facultativo durante a verificação.
- **Fundamento:** a verificação física ocorre em várias passagens, cada uma ajustando a anterior. O registro definitivo é feito após a última passagem.

### Estados de conservação
- **Decisão:** Bom, Regular, Péssimo e Inservível (manual, 9.1). "Ruim", presente nas planilhas, é convertido em "Péssimo" (migração 0021; o histórico anterior não é reescrito).

### Eliminação de registro feito por equívoco
- **Decisão:** exclusiva da CPAT. O número fica vago, salvo se for o último do inventário, caso em que é liberado. Bloqueada para bens com trajetória (transferências) ou com baixa parcial.
- **Fundamento:** preservar a continuidade da numeração e não apagar movimentações com efeito em outro inventário.

### Baixa parcial
- **Decisão:** conjunto registrado como item único, com as peças discriminadas na descrição (opção A). A baixa parcial corrige descrição e valor; contabilmente é reavaliação. Valor pro rata, todas as peças com o mesmo valor.
- **Fundamento:** compatibilidade com as planilhas existentes, sem conversão de dados.
- **Descartado por ora:** composição estruturada (opção B: peças como registros próprios; itens idênticos controlados por quantidade). Ver `pendencias.md`.

### Marcação de conjunto de peças
- **Decisão:** campo próprio no bem ("conjunto de peças"). O operador marca na incorporação; depois, apenas a CPAT altera. Bens importados: marcados automaticamente só com "COM N PEÇAS" na descrição ou com baixa parcial registrada; os demais, "não avaliados", com os prováveis conjuntos listados na aba Problemas para avaliação manual.
- **Fundamento:** a identificação pela descrição produzia falsos positivos. Exemplo: bem 530, Residência de Porto Príncipe, em que "3 prateleiras" e "30 kg/cada" resultavam em 33 peças. Na base de teste, 1.733 bens seriam indicados como conjuntos, em sua maioria indevidamente.
- **Uso futuro:** as avaliações registradas (sim e não) servem para medir a precisão dos termos de busca e aprimorar a marcação automática em importações futuras.

### Transferência entre postos
- **Decisão:** duas etapas (envio e chegada). A origem escolhe o posto; o destino escolhe o inventário. O destino informa o valor na sua moeda, sem conversão automática. Origem e destino podem cancelar. O destino pode receber sem envio registrado. Dentro do mesmo posto, a transferência é simultânea.
- **Fundamento:** o bem permanece sob responsabilidade da origem até a chegada (manual, 10.7). A taxa de câmbio aplicável é definida pelo posto de destino.

### Bem em trânsito
- **Decisão:** nenhuma alteração é admitida enquanto o trânsito estiver aberto; o trânsito deve ser concluído ou cancelado antes.
- **Fundamento:** evitar estados incoerentes entre origem e destino (por exemplo, bem baixado na origem com trânsito aberto, que o destino não consegue receber).
- **Em aberto:** tratamento do bem extraviado durante o trânsito.

### Números repetidos na importação
- **Decisão:** nenhuma das linhas com o mesmo número é importada.
- **Fundamento:** nas planilhas analisadas, as linhas repetidas correspondem a bens diferentes; importar a primeira e descartar as demais excluía bens sem indicação na base.
- **Descartado:** importar a primeira ocorrência (comportamento anterior).

### Bens de terceiros
- **Decisão:** inventário de nome padronizado ("Bens de terceiros"), sem conta obrigatória, excluído de todas as somas contábeis. Transferência entre terceiros e patrimônio não é permitida; faz-se por baixa e nova incorporação.
- **Fundamento:** os bens não pertencem à União e não são registrados no SIAFI.
- **Em aberto:** revisão do tratamento, sem as restrições herdadas da planilha.

### Contabilidade
- **Decisão:** cálculo idêntico ao da planilha de patrimônio. Termo inicial na data de aquisição (ou de incorporação); primeira parcela no último dia do primeiro mês completo; depreciação acumulada truncada por bem.
- **Fundamento:** permitir a conciliação com o SIAFI sem diferenças de arredondamento. Validação: 7 planilhas, 10.410 bens, nenhuma diferença.
- **Detalhe técnico:** multiplicar antes de dividir; a ordem inversa gerava diferenças de 0,01.

### Postos não siafizados
- **Decisão:** contabilidade consolidada pelo EFNY, sempre em USD; relatório restrito aos perfis EFNY e CPAT.

### Data da última movimentação
- **Decisão:** a "última movimentação" do posto é a data lançada na movimentação (incorporação, baixa), não a data da alteração no sistema.

### Importação de planilhas pelo sistema
- **Decisão:** importação pela CPAT, com simulação prévia. O inventário importado fica provisório (bloqueado para operações, inclusive da CPAT) até a liberação manual pela CPAT; enquanto provisório, pode ser apagado.
- **Fundamento:** permitir a correção da planilha e nova importação sem resíduos. O bloqueio impede que operações feitas sobre dados ainda não conferidos se percam com a exclusão.
- **Descartado:** liberação automática na primeira operação (um lançamento encerraria o prazo de correção sem conferência); guarda da planilha original.

### SIAFI
- **Decisão:** o sistema não acessa o SIAFI. A conciliação é feita pela comparação dos totais por conta.

### Geração de planilhas no modelo antigo
- **Decisão:** não é funcionalidade do sistema. Quando necessária (por exemplo, durante a transição), é feita por script externo a partir de cópia do banco.
- **Fundamento:** evitar que o sistema perpetue o formato que pretende substituir.

## Técnica

### Pilha
- **Decisão:** Django e SQLite, sem serviços externos.
- **Fundamento:** hospedagem simples no protótipo. Os pontos dependentes do SQLite constam de `implantacao.md`.

### Busca sem acentos
- **Decisão:** função `sem_acento` registrada no SQLite e consulta `__semacento`.
- **Fundamento:** o SQLite não compara texto desconsiderando acentos. Em outro banco, o código recorre a comparação comum, sem esse recurso.

### Relatório contábil da SERE
- **Decisão:** subconsultas em vez de listas de identificadores; planilha gerada em modo de escrita contínua; aba de bens opcional.
- **Fundamento:** o relatório consolidado excedia o limite de variáveis do SQLite e o tempo de resposta do servidor (erro 502).

### Leitura por câmera
- **Decisão:** leitor nativo do navegador ou zxing-wasm servido pelo próprio sistema.
- **Fundamento:** dispensar dependência de serviços externos.
