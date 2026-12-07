# Patrimônio do MRE – protótipo

Sistema web para o registro do patrimônio dos postos no exterior e da SERE, pensado para substituir as planilhas de patrimônio (uma por inventário, cerca de 400 hoje). É um **protótipo**: serve para testar o fluxo com dados reais e discutir as regras com quem as usa. Não é sistema oficial.

Tecnologia: Python 3.13, Django 5.2, SQLite (trocar por PostgreSQL é configuração), sem dependências de serviços externos.

- Regras de negócio e decisões tomadas: [`docs/regras-de-negocio.md`](docs/regras-de-negocio.md)
- Por onde começar a ler o código: seção [Mapa do código](#mapa-do-código)

## Conceitos

| Termo | O que é |
|---|---|
| **Posto** | Unidade gestora (embaixada, consulado, SERE). Siafizado ou não (os não siafizados têm a contabilidade feita pelo EFNY), cidade, país, continente. |
| **Inventário** | Conjunto de bens de um espaço do posto: "Chancelaria" (obrigatório), "Residência", outros. Cada um tem moeda. "Bens de terceiros" é um inventário especial: bens que estão no posto mas não são da União; não entra na contabilidade. |
| **Conta** | Conta patrimonial do SIAFI (ex.: 123110303 – Mobiliário em geral; no dia a dia, só os 4 últimos dígitos: 0303). Define valor residual e vida útil para a depreciação. |
| **Bem** | O objeto físico. Pode passar por vários inventários ao longo da vida (transferências). |
| **Número** | Número de registro dentro de um inventário. Sem bem = número vago. Nunca é reaproveitado para outro bem. |
| **Vínculo** | A passagem de um bem por um inventário: da incorporação à baixa, com descrição, estado, valor, local, responsável e observações. É a "linha da planilha". |
| **Local** | Prédio · andar · sala, por inventário. |
| **Unidade** | Só na SERE: unidade administrativa responsável pela carga dos bens (ex.: DP, CPAT). |
| **Verificação** | Conferência física: parcial (alguns bens) ou inventário físico completo. |
| **Campanha** | Só na SERE: o inventário físico anual, feito por unidade. |

Todas as tabelas têm histórico automático de alterações (quem, quando, valor anterior), visível na ficha de cada bem.

## O que o sistema faz

**Consulta e busca.** Todos os usuários veem todos os postos. A página inicial lista a SERE e os postos por continente e país; a busca de bens procura em todos os inventários, sem diferenciar acentos, e aceita expressões entre aspas (`"Fayga Ostrower"`).

**Movimentações** (`inventario/services.py`): incorporação (um bem ou lote), transferência entre inventários, baixa (um bem ou lote), reincorporação, baixa parcial de conjuntos (faqueiros, aparelhos de jantar: reduz peças e valor pro rata) e registro de número vago. Cada movimentação pede o expediente em que o posto informou a CPAT.

**Verificações** (`inventario/verificacao.py`):

- *Verificação parcial*: confere alguns bens. Cada leitura corrige na hora local, estado, responsável e observações (com "desfazer").
- *Inventário físico*: o inventário inteiro, por sala. Gera as sete listas do manual (ativos encontrados, baixados encontrados, não encontrados, sem etiqueta, etiqueta repetida, não condizentes, etiqueta de outro inventário), o relatório em PDF para assinatura e, ao final, aplica os resultados ao cadastro.
- A coleta foi pensada para celular: número digitado, leitor de código de barras (funciona como teclado) ou câmera.
- A CPAT pode corrigir qualquer campo de um bem a partir das listas da verificação.

**SERE** (`inventario/unidades.py`, `inventario/campanha.py`): carga por unidade, salas com unidade responsável e o inventário físico anual — a CPAT abre a campanha, cada unidade confere as suas salas e envia o relatório, a CPAT devolve ou processa.

**Contabilidade** (`inventario/contabilidade.py`): saldo de cada conta e da depreciação associada, por mês ou período, com as movimentações que explicam a diferença entre o início e o fim. Um relatório por posto siafizado e o consolidado "EFNY - Não Siafizados" (em USD, visível só para o EFNY e a CPAT), com detalhamento conta → posto → inventário → bem e planilha para baixar. O cálculo reproduz o da planilha de patrimônio e foi conferido, bem a bem, contra planilhas reais.

**Acesso** (`inventario/permissoes.py`, `inventario/pedidos_acesso.py`): qualquer pessoa pode se cadastrar e pedir um perfil; a CPAT aprova.

| Perfil | Pode |
|---|---|
| Consulta | Ver tudo, exceto a contabilidade dos postos não siafizados. |
| Operador | Movimentar e verificar os inventários dos postos indicados. |
| Inventariante | Fazer o inventário físico anual das unidades indicadas (SERE). |
| EFNY | Ver a contabilidade dos postos não siafizados ("EFNY - Não Siafizados"). Pode ser somado a outro perfil. |
| CPAT | Tudo, em todos os postos; aprova pedidos de acesso; cadastra unidades e contas. |

**Importação** (`inventario/importacao/planilha.py`): lê uma planilha de patrimônio no modelo da CPAT e gera um relatório das ocorrências (linhas não importadas, datas inconsistentes, baixas sem expediente etc.).

## Mapa do código

Tudo fica no app `inventario/`. As regras ficam em módulos próprios; as telas (`views*.py`) só recebem o pedido, chamam a regra e mostram o resultado.

| Arquivo | Conteúdo |
|---|---|
| `models.py` | Tabelas (Posto, Inventário, Conta, Bem, Número, Vínculo, Local, Verificação, Unidade, Campanha…). Bom ponto de partida. |
| `services.py` | Movimentações: incorporar, transferir, baixar, reincorporar, baixa parcial. |
| `verificacao.py` | Verificação parcial e inventário físico: leituras, listas, encerramento, aplicação dos resultados. |
| `campanha.py` | Inventário físico anual da SERE e regras de colisão entre relatórios. |
| `unidades.py` | Unidades responsáveis e de-para da carga (SERE). |
| `locais.py` | Locais (prédio · andar · sala) e de-para das localizações escritas nas planilhas. |
| `contabilidade.py` | Depreciação e relatório conta × depreciação. As funções de cálculo não dependem do banco. |
| `contabilidade_xlsx.py` | Relatório contábil em planilha. |
| `busca.py` | Busca sem diferenciar acentos (função registrada no SQLite). |
| `problemas.py` | Aba "Problemas" do inventário: inconsistências calculadas sobre os dados. |
| `relatorio.py` | PDF do relatório da verificação física. |
| `permissoes.py` | Quem pode ver e fazer o quê. |
| `pedidos_acesso.py` | Cadastro e pedidos de perfil. |
| `importacao/planilha.py` | Importação das planilhas de patrimônio. |
| `views.py`, `views_*.py` | Telas, separadas por assunto (verificação, campanha, unidades, contabilidade, acesso). |
| `forms.py` | Formulários das telas. |
| `admin.py` | Painel de administração (`/admin/`). |
| `templates/inventario/` | HTML das telas. |
| `static/inventario/` | CSS (`app.css`), leitura por câmera (`leitor.js`), escolha de local em três etapas (`local3.js`). |
| `management/commands/` | Comandos de manutenção: importar e substituir planilhas, cópia de segurança, compactar o banco, usuários de demonstração. |
| `migrations/` | Evolução do banco. Algumas também corrigem dados. |
| `tests.py` | Testes automáticos. Cada classe cobre um assunto e serve de exemplo das regras (ex.: `ContabilidadeTests`, `BaixaParcialTests`). |

Leitura por câmera: leitor nativo do navegador quando existe; senão o zxing-cpp compilado para WebAssembly (zxing-wasm, licença MIT; zxing-cpp, Apache 2.0), servido pelo próprio sistema. Etiquetas do MRE: Code 128, só o número.

## Rodar localmente

```
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Abrir http://127.0.0.1:8000/. O banco não faz parte do repositório. Para ter dados, importe uma planilha:

```
python manage.py importar_planilha arquivo.xlsx --posto "CG Londres" --inventario Chancelaria
```

Opções: `--cidade`, `--pais`, `--continente` (preenchem o posto se estiver vazio). Relatório de ocorrências em `relatorios/` (.md e .csv). As colunas são localizadas pelo nome do cabeçalho.

Outros comandos:

- `substituir_inventario arquivo.xlsx --posto SERE --inventario "Inventário Geral"`: troca os bens por uma planilha nova, mantendo locais e de-para.
- `criar_usuarios_demo --senha UMA_SENHA`: usuários de demonstração.
- `exportar_banco`: cópia de segurança em `~/backups/` (mantém as 3 últimas).
- `compactar_banco`: libera espaço do banco.

Testes: `python manage.py test inventario`

## Servidor de demonstração (PythonAnywhere)

Os dados do servidor são a referência: atualizações trazem só código e migrações; o `db.sqlite3` de lá nunca é substituído.

```
workon patrimonio
cd ~/sistema && git pull && pip install -r requirements.txt && python manage.py migrate && python manage.py collectstatic --noinput
```

Depois, *Web* → *Reload*. O arquivo WSGI define `DJANGO_ALLOWED_HOSTS`, `DJANGO_DEBUG=0` e `DJANGO_SECRET_KEY` (a chave não fica no repositório). Arquivos estáticos: WhiteNoise.
