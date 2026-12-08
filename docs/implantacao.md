# Características técnicas para implantação

Descrição do que é entregue e dos pontos que dependem do ambiente de hospedagem. Não pressupõe infraestrutura específica.

## 1. Componentes

- Aplicação web em Python 3.13 e Django 5.2.
- Dependências, com versões fixadas em `requirements.txt`: django-simple-history (histórico de alterações), openpyxl (planilhas), reportlab (PDF), WhiteNoise (arquivos estáticos).
- Sem dependência de serviços externos em tempo de execução. O leitor de código de barras por câmera (zxing-wasm) é servido pelo próprio sistema.

## 2. Banco de dados

- O protótipo utiliza SQLite. O banco é definido em `DATABASES` (`config/settings.py`); o caminho do arquivo, pela variável `DJANGO_DB_PATH`.
- O modelo de dados e as migrações não utilizam recursos específicos do SQLite, salvo os seguintes pontos:
  - `inventario/busca.py`: busca sem distinção de acentos, por função registrada no SQLite. Em outro banco, o código recorre a comparação sem distinção de maiúsculas, porém sensível a acentos;
  - comandos `exportar_banco` e `compactar_banco`: cópia de segurança e compactação do arquivo SQLite.
- Os dados atuais encontram-se no banco do servidor de demonstração e são entregues como arquivo SQLite.

## 3. Autenticação e perfis

- Contas de usuário próprias do sistema (autenticação padrão do Django). Cadastro pelo próprio usuário, solicitação de perfil e aprovação pela CPAT (`inventario/pedidos_acesso.py`).
- Perfis e abrangência (postos, unidades) registrados em `PerfilUsuario`, independentemente do mecanismo de autenticação.
- Dados pessoais armazenados: os das contas de usuário (nome de usuário, nome, e-mail) e a autoria registrada no histórico de alterações.

## 4. Configuração

- Variáveis de ambiente: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG` (`0` em produção), `DJANGO_ALLOWED_HOSTS`, `DJANGO_DB_PATH`.
- `SECURE_PROXY_SSL_HEADER` está configurado para o proxy HTTPS do servidor de demonstração.
- Não configurados no protótipo: `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, HSTS. O comando `python manage.py check --deploy` relaciona os itens de configuração de segurança do Django.
- Arquivos estáticos: reunidos por `python manage.py collectstatic` e servidos por WhiteNoise.

## 5. Arquivos fora do repositório

- `documentos/manual-patrimonio-2022.pdf`: Manual de Patrimônio e Inventário, servido pelo sistema.
- `relatorios/`: relatórios de ocorrências gerados na importação de planilhas.
- Banco de dados (item 2).

## 6. Volume e desempenho

- Maior inventário: SERE, cerca de 60 mil bens. Total na base atual: cerca de 65 mil bens.
- Tempos medidos no servidor de desenvolvimento: relatório contábil consolidado, cerca de 1,5 s; planilha contábil com a aba de bens, cerca de 7 s; aba Problemas da SERE, cerca de 1,5 s.

## 7. Testes e documentação

- Testes automatizados: `python manage.py test inventario`.
- `README.md`: visão geral, estrutura do código, execução e comandos.
- `docs/regras-de-negocio.md`, `docs/decisoes.md`, `docs/pendencias.md`: regras, fundamentação e itens não implementados.
- `CLAUDE.md`: instruções para desenvolvimento assistido por IA.
- As regras de negócio são definidas pela CPAT. O histórico de commits registra cada alteração.

## 8. Itens entregues

1. Repositório, com documentação e histórico de commits.
2. Cópia do banco do servidor de demonstração.
3. Manual de Patrimônio e Inventário (PDF).
4. Relação de usuários e perfis em uso.
