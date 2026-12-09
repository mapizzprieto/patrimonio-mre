# Patrimônio do MRE – protótipo

Sistema web de registro do patrimônio dos postos no exterior e da SERE, concebido para substituir as planilhas de patrimônio. Trata-se de protótipo, destinado a testes com dados reais e à validação das regras de negócio; não constitui sistema oficial.

Tecnologia: Python 3.13, Django 5.2, SQLite. Não há dependência de serviços externos.

Documentação:

| Documento | Conteúdo |
|---|---|
| [`docs/regras-de-negocio.md`](docs/regras-de-negocio.md) | Regras de negócio. |
| [`docs/decisoes.md`](docs/decisoes.md) | Fundamentação das decisões e alternativas descartadas. |
| [`docs/pendencias.md`](docs/pendencias.md) | Itens identificados e não implementados. |
| [`docs/implantacao.md`](docs/implantacao.md) | Características técnicas e itens entregues. |
| [`CLAUDE.md`](CLAUDE.md) | Instruções para desenvolvimento assistido por IA. |

## Conceitos

| Termo | Definição |
|---|---|
| Posto | Unidade gestora (embaixada, consulado, SERE). Siafizado ou não siafizado; cidade, país, continente. |
| Inventário | Conjunto de bens de uma dependência do posto: "Chancelaria" (obrigatório), "Residência" ou outra. Possui moeda. O inventário "Bens de terceiros" registra bens que não pertencem à União e não integra a contabilidade. |
| Conta | Conta patrimonial do SIAFI (ex.: 123110303). Define valor residual e vida útil para a depreciação. |
| Bem | Objeto físico. Pode integrar sucessivos inventários, por transferência. |
| Número | Número de registro no inventário. Número sem bem é número vago. Não é reatribuído. |
| Vínculo | Permanência de um bem em um inventário, da incorporação à baixa: descrição, estado, valor, local, responsável, observações. Corresponde à linha da planilha. |
| Local | Prédio, andar e sala, por inventário. |
| Unidade | Exclusivo da SERE: unidade administrativa responsável pela carga patrimonial. |
| Verificação | Conferência física, parcial ou completa (inventário físico). |
| Campanha | Exclusivo da SERE: inventário físico anual por unidade. |

Todas as tabelas mantêm histórico de alterações (autor, data, valor anterior).

## Funcionalidades

- **Consulta e busca.** Todos os usuários consultam todos os postos, exceto a contabilidade dos não siafizados. A busca de bens abrange todos os inventários, desconsidera acentos e aceita expressões entre aspas.
- **Movimentações** (`services.py`). Incorporação, individual ou em lote; transferência entre inventários do posto e entre postos (envio, trânsito e confirmação de chegada); baixa, individual ou em lote; reincorporação; baixa parcial de conjuntos, com valor pro rata; registro de número vago. Cada movimentação registra o expediente de comunicação à CPAT.
- **Verificações** (`verificacao.py`).
  - Verificação parcial: cada leitura corrige de imediato local, estado, responsável e observações, com possibilidade de reversão.
  - Inventário físico: conferência integral por sala, com as sete listas previstas no manual, relatório em PDF para assinatura e aplicação dos resultados ao cadastro.
  - Coleta por digitação, leitor de código de barras ou câmera do celular.
  - A CPAT pode corrigir qualquer campo a partir das listas da verificação.
- **SERE** (`unidades.py`, `campanha.py`). Carga patrimonial por unidade, unidade responsável por sala e inventário físico anual: abertura da campanha pela CPAT, conferência e envio pelas unidades, devolução ou processamento pela CPAT.
- **Contabilidade** (`contabilidade.py`). Saldo de cada conta e da depreciação associada, por mês ou período, com as movimentações que explicam a variação. Relatório por posto siafizado e consolidado "EFNY - Não Siafizados" (USD). Detalhamento por conta, posto, inventário e bem; exportação em planilha. O cálculo reproduz o da planilha de patrimônio.
- **Acesso** (`permissoes.py`, `pedidos_acesso.py`). Cadastro e solicitação de perfil pelo próprio usuário; aprovação pela CPAT.
- **Importação** (`importacao/planilha.py`, `views_importacao.py`). Leitura de planilha de patrimônio no modelo da CPAT, pela CPAT no sistema ou por comando, com simulação prévia e relatório de ocorrências. O inventário importado fica provisório até a liberação pela CPAT.

### Perfis

| Perfil | Atribuições |
|---|---|
| Consulta | Consulta, exceto a contabilidade dos postos não siafizados. |
| Operador | Movimentação e verificação dos inventários dos postos indicados. |
| Inventariante | Inventário físico anual das unidades indicadas (SERE). |
| EFNY | Contabilidade dos postos não siafizados. Acumulável com outro perfil. |
| CPAT | Todas as operações em todos os postos; aprovação de perfis; cadastro de unidades e contas. |

## Estrutura do código

Aplicação única: `inventario/`. As regras de negócio residem em módulos próprios; as views apenas recebem a requisição, invocam a regra e apresentam o resultado.

| Arquivo | Conteúdo |
|---|---|
| `models.py` | Modelo de dados. |
| `services.py` | Movimentações. |
| `verificacao.py` | Verificação parcial e inventário físico. |
| `campanha.py` | Inventário físico anual da SERE e regras de colisão entre relatórios. |
| `unidades.py` | Unidades responsáveis e de-para da carga (SERE). |
| `locais.py` | Locais e de-para das localizações das planilhas. |
| `contabilidade.py` | Depreciação e relatório conta × depreciação. Funções de cálculo independentes do banco. |
| `contabilidade_xlsx.py` | Exportação do relatório contábil. |
| `busca.py` | Busca sem distinção de acentos (função registrada no SQLite). |
| `problemas.py` | Inconsistências calculadas sobre os dados do inventário. |
| `relatorio.py` | PDF do relatório de inventário físico. |
| `permissoes.py` | Regras de acesso. |
| `pedidos_acesso.py` | Cadastro e solicitações de perfil. |
| `importacao/planilha.py` | Importação das planilhas de patrimônio. |
| `views.py`, `views_*.py` | Telas, por assunto. |
| `forms.py` | Formulários. |
| `admin.py` | Painel de administração (`/admin/`). |
| `templates/inventario/` | Modelos HTML. |
| `static/inventario/` | CSS, leitura por câmera (`leitor.js`), seleção de local (`local3.js`). |
| `management/commands/` | Comandos de manutenção. |
| `migrations/` | Migrações do banco, inclusive correções de dados. |
| `tests.py` | Testes automatizados, organizados por assunto. |

Leitura por câmera: leitor nativo do navegador, quando disponível; caso contrário, zxing-cpp compilado para WebAssembly (zxing-wasm, licença MIT; zxing-cpp, Apache 2.0), servido pelo próprio sistema. Etiquetas do MRE: Code 128, contendo apenas o número.

## Execução local

```
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

O banco de dados não integra o repositório. Importação de planilha:

```
python manage.py importar_planilha arquivo.xlsx --posto "CG Londres" --inventario Chancelaria
```

Opções `--cidade`, `--pais` e `--continente` preenchem o cadastro do posto, se vazio; `--provisorio` cria o inventário como provisório. O relatório de ocorrências é gravado em `relatorios/` (.md e .csv) e registrado no sistema, junto do inventário.

Demais comandos:

| Comando | Função |
|---|---|
| `substituir_inventario arquivo.xlsx --posto P --inventario I` | Substitui os bens de um inventário, preservando locais e de-para. |
| `criar_usuarios_demo --senha S` | Cria usuários de demonstração. |
| `exportar_banco` | Gera cópia de segurança em `~/backups/` (mantém as três mais recentes). |
| `compactar_banco` | Compacta o banco. |

Testes: `python manage.py test inventario`.

O Manual de Patrimônio e Inventário (versão 2022) é servido pelo sistema a partir de `documentos/manual-patrimonio-2022.pdf`. A pasta `documentos/` não integra o repositório; o arquivo deve ser copiado para o servidor.

## Servidor de demonstração (PythonAnywhere)

Os dados do servidor são a referência: atualizações transportam apenas código e migrações; o `db.sqlite3` do servidor não é substituído.

```
workon patrimonio
cd ~/sistema && git pull && pip install -r requirements.txt && python manage.py migrate && python manage.py collectstatic --noinput
```

Em seguida, *Web* → *Reload*. O arquivo WSGI define `DJANGO_ALLOWED_HOSTS`, `DJANGO_DEBUG=0` e `DJANGO_SECRET_KEY` (a chave não consta do repositório). Arquivos estáticos servidos por WhiteNoise.
