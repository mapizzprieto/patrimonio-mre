# Patrimônio do MRE – protótipo

Registro de inventários e movimentações (sem contabilidade nesta fase). Django + SQLite; troca para PostgreSQL é configuração.

## Estrutura

| Tabela | O que é |
|---|---|
| Posto | Unidade gestora. Siafizado (sim/não/não informado), cidade, país, continente |
| Função no posto | Chefe, gestor patrimonial, chefe da administração…, com início e fim |
| Inventário | Conjunto de bens de um espaço físico do posto. Nome único no posto; "Chancelaria" obrigatória; moeda |
| Conta | Conta SIAFI, com grupo antigo opcional |
| Bem | O objeto físico. Tem a conta e, se anterior ao sistema, a data da primeira incorporação no MRE |
| Número | Número de registro no inventário. Sem bem = vago. Nunca reatribuído |
| Vínculo | Passagem do bem por um inventário: incorporação → baixa, com descrição, estado, valor, localização, responsável |

Histórico automático de alterações em todas as tabelas (quem, quando, valor anterior).

## Operações (`inventario/services.py`)

- `incorporar` – bem novo, próximo número livre ou número vago (o uso do vago deve constar do expediente de incorporação).

Toda incorporação e toda baixa exigem expediente (comunicação do posto à CPAT; o sistema não presume a plataforma).
- `incorporar_lote` – N bens iguais ou lista de itens com campos variáveis, números consecutivos, uma transação.
- `transferir` – incorporação no destino; fecha a origem com a mesma data e expediente.
- `reincorporar` – vínculo novo no mesmo número e no mesmo bem.
- `baixar`, `baixar_lote` – lote: tudo ou nada. Motivo de baixa ainda não classificado (fora do MVP), exceto transferência, preenchida automaticamente.
- `registrar_vago`.

## Telas dos usuários

Endereço principal (`/`), com login. Perfis (definidos em Administração → Usuários → perfil):

- **CPAT**: vê todos os postos; visão geral com busca em todos os inventários; pode alterar a conta de um bem.
- **Operador**: vê e opera só os postos indicados (normalmente um; outros em caso de apoio).

Telas: início do posto (inventários e últimas movimentações) → inventário (lista com busca e filtros, seleção para baixa em lote, botões das operações) → ficha do bem (dados, trajetória entre inventários, histórico de alterações; editar, baixar, reincorporar).

Usuários de demonstração: `python manage.py criar_usuarios_demo --senha UMA_SENHA` cria `cpat.demo`, `gestor.cglondres` e `gestor.elondres`.

## Locais e de-para

Inventário → *Locais*: cadastro de locais (prédio · andar · sala) sem precisar abrir verificação, e de-para dos textos de localização herdados das planilhas. Para cada texto: associar a um local existente, criar um local novo (sugestão automática para o padrão "Nº ANDAR, X") ou marcar como "não é um local". *Aplicar de-para aos bens* preenche o local só dos bens que ainda não têm um (não sobrescreve o que veio de edição ou verificação), com registro no histórico.

## Verificações

Inventário → *Verificações*. Dois tipos:

- **Verificação parcial** (levantamento físico, manual 3.1.3/3.1.5): um ou mais bens, local definido ou não. Cada leitura corrige na hora estado, local e responsável do bem (campos em branco não alteram nada), com registro no histórico; *desfazer*, *não confere* e *etiqueta de outro inventário* revertem a correção. Discrepâncias ficam como ocorrências (listas 2, 4–7). Sem "não encontrados" e sem relatório. Várias podem estar abertas ao mesmo tempo.
- **Inventário físico**: o inventário inteiro, com as sete listas e relatório assinado. Um aberto por inventário.

### Inventário físico

- **Coleta** (pensada para celular): escolher ou criar o local (prédio · andar · sala) e registrar números digitando, com leitor de código de barras (USB/Bluetooth, funciona como teclado) ou com a câmera. Releitura de um número pergunta se é o mesmo bem ou outro item com a mesma etiqueta. Em cada leitura: *não confere* e *etiqueta de outro inventário*. Bens sem etiqueta são descritos no próprio local.
- **Listas**: 1 ativos encontrados · 2 baixados encontrados · 3 ativos não encontrados · 4 sem etiqueta · 5 mesma etiqueta em itens diferentes · 6 não condizentes com a descrição · 7 etiqueta de outro inventário. Na lista 4, o sistema sugere bens da lista 3 parecidos (palavras da descrição e último local) para identificação.
- **Encerramento**: congela as listas e gera o relatório em PDF com campos de assinatura (chefe do posto; em inventário que não é de residência, também chefe da administração e gestor patrimonial — nomes das funções registradas no posto).
- **Aplicar resultados**: atualiza local e estado dos bens encontrados, com registro no histórico.

Leitura por câmera (`static/inventario/leitor.js`, comum às coletas): leitor nativo do navegador quando existe; senão o zxing-cpp compilado para WebAssembly (zxing-wasm, MIT; zxing-cpp, Apache 2.0), servido pelo próprio sistema. Etiquetas do MRE: Code 128, só o número.

## SERE: unidades e inventário físico anual

Só em inventários marcados como "usa unidades" (hoje, SERE – Inventário Geral). Regras e decisões detalhadas no documento do projeto "unidades-e-inventario-anual-sere".

- **Unidades** (194, carregadas de `inventario/dados/unidades_sere.csv`): cadastro em árvore; carga inicial por de-para do texto da planilha → sigla; unidade de cada sala (Locais).
- **Bem**: unidade responsável (carga), responsabilidade individual, "não localizado".
- **Inventário físico anual**: a CPAT abre a campanha; cada unidade (perfil inventariante) confere as suas salas, sem lista ou com lista (método escolhido pela CPAT por unidade), e envia o relatório; a CPAT devolve ou processa. Regras de colisão em `inventario/campanha.py`.

## Administração (CPAT)

Painel em `/admin/` (só usuários com acesso à administração):

- **Inventário → abrir um inventário**: botões *Incorporar bem*, *Incorporar lote* (quantidade ou uma descrição por linha; revisão antes de gravar), *Receber transferência* (mostra o bem na origem antes de confirmar), *Baixar por números* (ex.: `1-250, 300`), *Registrar número vago*, *Ver bens*.
- **Vínculos**: busca e filtros (situação hoje, posto, inventário, estado, conta…). Ação *Baixar os vínculos selecionados* para baixa em lote do que estiver filtrado/selecionado.
- **Vínculo → abrir**: *Baixar*, *Reincorporar* (quando cabível), *Histórico do bem*; botão *Histórico* mostra cada alteração.

Bem, número e vínculo não são criados diretamente pelo painel: só pelas operações acima. Campos estruturais (bem, número, forma, origem, baixa) ficam travados na edição.

## Rodar

```
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

O banco não faz parte do repositório: os dados ficam no servidor. Importar uma planilha:

```
python manage.py importar_planilha arquivo.xlsx --posto "CG Londres" --inventario Chancelaria
```

Relatórios de ocorrências em `relatorios/` (.md e .csv). As colunas são localizadas pelo nome do cabeçalho; "Grupo antigo", "Código SIADS", "Descrição SIADS" e "Unidade responsável" são opcionais.

Substituir os bens de um inventário por uma planilha nova (mantém locais e de-para): `python manage.py substituir_inventario arquivo.xlsx --posto SERE --inventario "Inventário Geral"`

Testes: `python manage.py test inventario`

## Servidor (PythonAnywhere)

Os dados do servidor são a referência: atualizações trazem só código e migrações; nunca substituir o `db.sqlite3` de lá.

Atualizar (console Bash):

```
workon patrimonio
cd ~/sistema && git pull && pip install -r requirements.txt && python manage.py migrate && python manage.py collectstatic --noinput
```

Depois, *Web* → *Reload*.

Cópia de segurança: `python manage.py exportar_banco` (gera `~/backups/patrimonio-AAAAMMDD-HHMM.zip`, mantém as 3 últimas; baixar pela aba *Files*).
Compactar o banco: `python manage.py compactar_banco`.

O arquivo WSGI do PythonAnywhere define `DJANGO_ALLOWED_HOSTS`, `DJANGO_DEBUG=0` e `DJANGO_SECRET_KEY` (a chave não fica no repositório) e acrescenta ao `sys.path` a pasta do sistema e o `site-packages` do virtualenv. Arquivos estáticos: WhiteNoise.
