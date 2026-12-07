# RauvoTech ERP

Sistema de gestão interna para uma loja de informática e assistência técnica. O ERP centraliza cadastros, pedidos, atendimento, estoque e movimentações financeiras. Destina-se a funcionários, gestores e administradores.

**Primeira entrega funcional da 1ª VA · 08/12/2026**

[Aplicação publicada no Streamlit Community Cloud](https://rauvotech-erp.streamlit.app/)

Projeto acadêmico de Ciência da Computação da UFAPE, desenvolvido na disciplina de Sistemas de Informação e Tecnologias, com o professor Assuero Fonseca Ximenes, no período 2026.2.

## Objetivos e escopo da entrega

O sistema organiza as rotinas de venda e assistência técnica, mantém o histórico das operações e integra estoque e financeiro às operações comerciais. A entrega inclui seis módulos funcionais, persistência PostgreSQL, autenticação Google e autorização por perfil.

| Módulo | Funcionalidades entregues |
| --- | --- |
| Cadastros | Consulta e manutenção de clientes, fornecedores, categorias, produtos e serviços, conforme o perfil. |
| Compras | Pedidos, recebimentos parciais ou integrais, entradas em estoque, contas a pagar e cancelamento auditado. |
| Vendas | Orçamentos, pedidos, conferência de estoque, faturamento, contas a receber, cancelamento e comprovante comercial. |
| Estoque | Consulta de saldos por produto e localização, histórico, ajustes manuais, estornos e conferência de inventário. |
| Ordens de serviço | Abertura, diagnóstico, orçamento, aprovação, execução, conclusão e entrega. A conclusão registra o consumo de peças e a conta a receber quando aplicável. |
| Financeiro | Contas a pagar e a receber, lançamentos avulsos, liquidações, estornos, posição atual e consultas operacionais de caixa e competência. |

## Tecnologias e arquitetura

A execução local desta etapa foi validada com **Python 3.13.3** no Windows. O [requirements.txt](requirements.txt) fixa Streamlit com suporte a autenticação (1.68.0), Psycopg com distribuição binária (3.3.9), psycopg-pool (3.3.0) e pandas (3.1.2). A aplicação usa PostgreSQL, hospedado no Supabase na configuração publicada, e autenticação Google via OpenID Connect (OIDC).

| Caminho | Responsabilidade |
| --- | --- |
| `app.py` | Entrada Streamlit, fluxo de acesso, sessão e navegação. |
| `modules/` | Telas e formatação de apresentação. |
| `services/` | Validações, autorização por operação e coordenação dos fluxos de negócio. |
| `database/` | Consultas, conexões, transações, esquema e scripts de permissões. |
| `tests/` e `tests/integration/` | Testes unitários e de interface, integrações locais e diagnóstico de desempenho. |
| `docs/` | Modelo de dados e documentação de acesso. |
| `.streamlit/config.toml` | Tema e configuração de apresentação. |

A interface chama os serviços, que coordenam o acesso aos repositórios PostgreSQL. Os serviços delimitam as transações das operações integradas, como recebimento de compras e faturamento de vendas. O [modelo de dados](docs/modelo_dados.md) detalha entidades, auditoria, bloqueios e os contratos entre módulos.

## Guia rápido no Windows

### 1. Preparar o ambiente

Na raiz do repositório, em PowerShell, com o Python 3.13 instalado:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip check
```

Se a política do PowerShell impedir a ativação, use `.\.venv\Scripts\python.exe` no lugar de `python` nos comandos seguintes.

### 2. Preparar o PostgreSQL

Para uma **instalação nova**, use um banco dedicado chamado `postgres`, referenciado explicitamente pelo script de permissões. No Supabase, o administrador pode executar os scripts SQL pelo SQL Editor do projeto de destino.

1. Como proprietário ou administrador dos objetos, execute [schema.sql](database/schema.sql) para criar o esquema `rauvotech`.
2. Crie ou configure o login restrito `rauvotech_app`, com uma senha própria e sem privilégios administrativos ou propriedade sobre os objetos do ERP.
3. Execute [permissions.sql](database/permissions.sql) como administrador e revise as verificações de [usuários](database/usuarios_verificar_permissoes.sql), [estoque](database/estoque_verificar_permissoes.sql), [compras](database/compras_verificar_permissoes.sql), [vendas](database/vendas_verificar_permissoes.sql), [ordens de serviço](database/ordens_servico_verificar_permissoes.sql) e [financeiro](database/financeiro_verificar_permissoes.sql).
4. Cadastre o primeiro usuário autorizado conforme o [guia de autenticação](docs/autenticacao.md#cadastro-inicial).

Para uma base **já existente**, faça backup e revise a estrutura, a propriedade dos objetos e as permissões efetivas antes de aplicar scripts. Use somente os ajustes necessários, em uma cópia descartável antes da aplicação. Os contratos e instruções por módulo estão no [modelo de dados](docs/modelo_dados.md#histórico-saldos-e-consistência).

| Área | Scripts de atualização para instalações antigas |
| --- | --- |
| Usuários | [Proposta de permissões](database/usuarios_permissoes_migracao_proposta.sql), seguida da verificação. |
| Estoque | [Permissões](database/estoque_permissoes.sql), seguidas da verificação. |
| Compras | [Auditoria de cancelamento](database/compras_cancelamento_proposta.sql), [permissões](database/compras_permissoes.sql) e verificação. |
| Vendas | Após conferir as permissões de Compras, revise [auditoria e orçamentos](database/vendas_cancelamento_proposta.sql), [permissões](database/vendas_permissoes.sql) e verificação. |
| Ordens de serviço | [Migração de abertura e auditoria](database/ordens_servico_migracao_proposta.sql), [permissões](database/ordens_servico_permissoes.sql) e verificação. |

### 3. Configurar o acesso local

No Google Cloud, configure o consentimento e um cliente OAuth do tipo **Aplicativo da Web**. Autorize o callback local exato `http://localhost:8501/oauth2callback`. Na configuração publicada, use `https://rauvotech-erp.streamlit.app/oauth2callback`. Se a porta local mudar, atualize o callback no cliente OAuth e em `redirect_uri`. [Guia oficial do Streamlit para autenticação Google](https://docs.streamlit.io/develop/tutorials/authentication/google)

Crie `.streamlit/secrets.toml` apenas no ambiente de execução. O exemplo a seguir usa valores fictícios. Preencha localmente o host, a porta e o login do endpoint escolhido, e use um segredo aleatório forte para assinar cookies. Para o Supabase, mantenha a conexão com TLS e use o login restrito da aplicação. Mantenha o arquivo fora do Git e de pacotes de entrega.

```toml
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = "<SEGREDO_ALEATORIO_FICTICIO>"
client_id = "<ID_OAUTH_FICTICIO>"
client_secret = "<SEGREDO_OAUTH_FICTICIO>"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"

[database]
host = "db.example.invalid"
port = 5432
dbname = "postgres"
user = "rauvotech_app"
password = "<SENHA_FICTICIA>"
sslmode = "require"
```

O login requer uma conta Google com e-mail verificado e um cadastro prévio ativo em `rauvotech.usuarios`. O administrador do banco registra o e-mail em minúsculas e, se disponível, o identificador `google_sub`. A aplicação verifica a autorização a cada execução. Consulte o [guia de autenticação e controle de acesso](docs/autenticacao.md).

| Perfil | Acesso no ERP |
| --- | --- |
| Funcionário | Consulta aos módulos e acesso aos comprovantes disponíveis. |
| Gestor | Consultas, manutenção de cadastros e operações de gravação dos módulos, conforme as regras de cada fluxo. |
| Administrador | Permissões operacionais do gestor e exclusão definitiva de cadastros quando as regras e vínculos permitem. |

### 4. Executar a aplicação

Use um shell de execução separado do shell de testes. A aplicação precisa de `RAUVOTECH_MODO_TESTE` desativado para consultar o ambiente configurado.

```powershell
Remove-Item Env:RAUVOTECH_MODO_TESTE -ErrorAction SilentlyContinue
python -m streamlit run app.py
```

Abra `http://localhost:8501` e entre com uma conta previamente autorizada.

## Conexões PostgreSQL

A conexão direta é o padrão. Para usar o pool opcional, inicie o processo com `RAUVOTECH_POOL=1`, um endpoint PostgreSQL direto ou em modo de sessão e o login restrito `rauvotech_app`. O pool abre conexões sob demanda, com até quatro conexões por processo, oito pedidos em espera e limite de 12 segundos para obter uma conexão. A porta 6543 é recusada nesse modo.

Para voltar à conexão direta, pare a aplicação e reinicie com `RAUVOTECH_POOL=0` ou sem a variável. Reinicie o processo também após alterações na configuração de conexão. A aplicação não repete automaticamente uma gravação se o resultado do commit for incerto.

## Testes e diagnóstico de desempenho

### Testes unitários e de interface

Execute na raiz do projeto. O executor seguro ativa o bloqueio da conexão padrão antes de descobrir os testes, inclusive para threads e workers do pool.

```powershell
$env:RAUVOTECH_MODO_TESTE = '1'
$env:RAUVOTECH_POOL = '0'
.\.venv\Scripts\python.exe -m tests.executar_unitarios
```

### Integrações locais opcionais

Use um shell sem variáveis de conexão `PG*` e binários locais do PostgreSQL 17 ou superior. Os executores criam clusters descartáveis em `127.0.0.1`, com porta dinâmica e configuração explícita, e os encerram ao final. Execute os cenários em ambiente isolado do banco oficial. Ajuste o caminho de `--pg-bin` à instalação local.

```powershell
$pgBin = 'C:\Program Files\PostgreSQL\18\bin'
.\.venv\Scripts\python.exe -m tests.integration.compras_concorrencia --pg-bin $pgBin
.\.venv\Scripts\python.exe -m tests.integration.vendas_concorrencia --pg-bin $pgBin
.\.venv\Scripts\python.exe -m tests.integration.estoque_concorrencia --pg-bin $pgBin
.\.venv\Scripts\python.exe -m tests.integration.ordens_servico_concorrencia --pg-bin $pgBin
.\.venv\Scripts\python.exe -m tests.integration.financeiro_concorrencia --pg-bin $pgBin
.\.venv\Scripts\python.exe -m tests.integration.conexao_pool --pg-bin $pgBin
```

### Comparação de desempenho local

No mesmo tipo de ambiente isolado, execute o roteiro com cada modo de conexão:

```powershell
$pgBin = 'C:\Program Files\PostgreSQL\18\bin'
$env:RAUVOTECH_POOL = '0'
.\.venv\Scripts\python.exe -m tests.integration.desempenho --pg-bin $pgBin
$env:RAUVOTECH_POOL = '1'
.\.venv\Scripts\python.exe -m tests.integration.desempenho --pg-bin $pgBin
```

O roteiro usa dados sintéticos equivalentes, uma amostra fria e três aquecidas, e cobre recebimento financeiro, paginação de estoque e detalhe de venda. O `AppTest` mede a execução do servidor Streamlit e do banco local. Latência de produção e renderização no navegador ficam fora dessa medição.

O diagnóstico `RAUVOTECH_DIAGNOSTICO=1` separa conexões físicas, empréstimos, transações e chamadas explícitas de SQL. A abertura assíncrona é atribuída ao primeiro empréstimo, e o tempo de espera pode incluir essa abertura. Os registros agregados omitem SQL, parâmetros e dados dos usuários.

## Limitações conhecidas

- Os comprovantes HTML de vendas e de ordens de serviço são comerciais e não fiscais. O ERP não emite documentos fiscais nem processa pagamentos ou conciliação bancária.
- A conclusão de ordens de serviço confere o saldo e registra o consumo integral de peças. Uma ordem entregue encerra o fluxo operacional de cancelamento dessa OS.
- Históricos migrados podem conter lacunas de auditoria anteriores à implantação dos respectivos controles.
- Se a conexão cair durante a confirmação de uma operação, consulte o histórico antes de reenviá-la. A proteção dos formulários não garante idempotência transacional completa.
- O escopo da primeira VA inclui consultas e resumos operacionais já disponíveis nos módulos. O BI e a documentação analítica ficam para a segunda VA.
