# Instruções para sessões de desenvolvimento assistido por IA

Este arquivo é lido no início de cada sessão. Aplica-se igualmente a desenvolvedores humanos.

## Contexto

Protótipo do sistema de patrimônio do MRE, destinado a substituir as planilhas de patrimônio dos postos e da SERE. Descrição geral: `README.md`. Regras de negócio: `docs/regras-de-negocio.md`. Fundamentação das decisões: `docs/decisoes.md`. Itens adiados: `docs/pendencias.md`. Características técnicas para implantação: `docs/implantacao.md`.

## Regras de domínio

- As regras de negócio são definidas pela CPAT, não pela equipe técnica nem pela IA.
- Não implementar regra inferida. Em caso de dúvida sobre o domínio, perguntar antes de alterar o código, apresentando as alternativas e suas consequências.
- Toda regra nova ou alterada deve ser registrada em `docs/regras-de-negocio.md` e, quando houver escolha entre alternativas, em `docs/decisoes.md`.
- Referência normativa: Manual de Patrimônio e Inventário, versão 2022 (`documentos/manual-patrimonio-2022.pdf`, fora do repositório). Citar o item do manual apenas após conferi-lo no texto.

## Dados

- O banco do servidor é a referência. Atualizações transportam apenas código e migrações; o banco do servidor nunca é substituído.
- Correções de dados são feitas por migração ou comando de gestão, nunca por edição manual do banco.
- Migrações de dados usam modelos históricos (`apps.get_model`), não os modelos importados de `models.py`.
- Todas as tabelas mantêm histórico (django-simple-history). Alterações feitas por código devem preencher `_change_reason` quando o motivo não for evidente.
- Os dados de patrimônio são públicos.

## Código

- Regras de negócio residem em módulos próprios (`services.py`, `verificacao.py`, `contabilidade.py` etc.). As views recebem a requisição, invocam a regra e apresentam o resultado.
- Movimentações são transacionais (`@transaction.atomic`) e validam com `ValidationError`.
- Cálculos contábeis em `Decimal`; multiplicar antes de dividir; truncamento por bem (ver `docs/decisoes.md`).
- Toda alteração de regra acompanha teste em `inventario/tests.py`. Antes de qualquer commit: `python manage.py test inventario`.
- Consultas sobre o inventário da SERE (cerca de 60 mil bens) devem evitar listas de identificadores em `IN (...)`; usar subconsultas.
- Partes dependentes do SQLite: `busca.py` (função `sem_acento`), comandos `exportar_banco` e `compactar_banco`.

## Linguagem

- Interface, documentação e mensagens de commit em português, em linguagem formal e concisa. Sem adjetivação nem expressões informais.
- Mensagens de commit: primeira linha com o assunto e a alteração; corpo, se necessário, com o que muda para o usuário.

## Atualização do servidor de demonstração

Ver `README.md`, seção "Servidor de demonstração". Após o push, informar os comandos ao responsável pelo servidor, indicando se há migração nova.
