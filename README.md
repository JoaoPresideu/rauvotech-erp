
# RauvoTech ERP

Sistema integrado de gestão de uma loja de informática
e assistência técnica, destinado a funcionários e gestores.

## Projeto acadêmico

- Instituição: UFAPE
- Curso: Ciência da Computação
- Disciplina: Sistemas de Informação e Tecnologias
- Professor: Assuero Fonseca Ximenes
- Período: 2026.2

## Módulos do sistema

- Cadastros
- Compras
- Vendas
- Estoque
- Ordens de serviço
- Financeiro
- Autenticação e controle de acesso
- Business Intelligence (segunda VA)

## Tecnologias previstas

- Python
- Streamlit
- PostgreSQL
- Supabase
- Autenticação Google
- GitHub
- Streamlit Community Cloud

## Etapas de desenvolvimento

### 1ª VA

Desenvolvimento do ERP funcional, integração dos módulos,
persistência dos dados e documentação técnica.

### 2ª VA

Implementação do dashboard de Business Intelligence,
indicadores gerenciais e documentação analítica.

## Situação atual

Projeto em desenvolvimento incremental.
Ambiente configurado, com controle de acesso e módulos de Cadastros, Estoque, Compras e Vendas implementados.

[Documentação técnica de autenticação e controle de acesso](docs/autenticacao.md)

[Documentação técnica do módulo de cadastros](docs/modelo_dados.md#módulo-de-cadastros)

[Documentação técnica do módulo de estoque](docs/modelo_dados.md#módulo-de-estoque)

## Compras

Em **Compras**, pesquise pelo ID, fornecedor ou documento, filtre por situação e data de criação e selecione um pedido para consultar itens, responsáveis, entradas, estornos e contas a pagar. Funcionários têm acesso de consulta. Gestores e administradores também podem registrar, receber e cancelar pedidos.

1. Em **Nova compra**, selecione um fornecedor ativo, adicione os produtos com quantidade, custo histórico e desconto total de cada linha, confira o total e confirme o pedido. A confirmação guarda o cabeçalho e os itens em uma transação.
2. Em **Consultar compras**, abra o pedido e clique em **Preparar operações**. Informe as quantidades da entrega para cada item e a localização comum à operação. Quando o total líquido for positivo, informe o vencimento. Cada confirmação registra as entradas e reconhece a obrigação a pagar na mesma transação. Os descontos são rateados cumulativamente em centavos. O pedido fica parcialmente recebido até completar todos os itens.
3. Para cancelar, prepare a operação, confirme e informe a justificativa. O cancelamento integral preserva o pedido e estorna as entradas nas localizações originais. Títulos em aberto ou com liquidações integralmente estornadas são cancelados. Pagamentos ainda efetivos e saldo insuficiente bloqueiam toda a operação.

A revisão de recebimento invalida formulários antigos quando o histórico muda. Compras canceladas exibem as quantidades solicitadas e o histórico de entradas e estornos, com a coluna **Pendente** oculta. Vendas deve reutilizar os serviços de Estoque. Financeiro deve bloquear e revalidar o título antes de liquidar ou estornar. Veja os [contratos e a ordem dos bloqueios](docs/modelo_dados.md#módulo-de-compras).

### Aplicação manual no Supabase

Em uma instalação **existente sem auditoria de Compras**, execute no SQL Editor com o papel proprietário ou administrador dos objetos, nesta ordem:

1. [compras_cancelamento_proposta.sql](database/compras_cancelamento_proposta.sql) adiciona os campos e as restrições, preservando o histórico. Pule este passo se a estrutura já tiver sido instalada.
2. [compras_permissoes.sql](database/compras_permissoes.sql) restringe apenas as concessões de Compras e Financeiro e verifica a proteção já existente de Estoque.
3. [compras_verificar_permissoes.sql](database/compras_verificar_permissoes.sql) lista os privilégios efetivos por papel, as colunas atualizáveis, a propriedade das tabelas e os pré-requisitos dos bloqueios. Aplique a versão da aplicação após conferir os resultados.

Em uma instalação **nova**, execute [schema.sql](database/schema.sql), configure o papel `rauvotech_app` conforme o projeto, execute [permissions.sql](database/permissions.sql) e rode a mesma verificação. O esquema novo já inclui auditoria obrigatória. Em instalações migradas, cancelamentos anteriores podem continuar sem responsável e motivo, pois esses dados não foram registrados. Novos cancelamentos exigem ambos.

### Testes de Compras

Execute na raiz do repositório em PowerShell. Indique os binários locais do PostgreSQL 17 ou superior no teste de integração.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m tests.integration.compras_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
.\.venv\Scripts\python.exe -m tests.integration.estoque_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
```

Cada teste de integração cria e encerra seu próprio cluster local descartável, restrito a `127.0.0.1`. Compras testa banco novo e instalação anterior no mesmo cluster, incluindo migração, permissões diretas e herdadas, cancelamentos, recebimentos concorrentes e rollback. Estoque valida a proteção do histórico e o bloqueio de saídas concorrentes.

Em uma instância local descartável preparada para a interface, valide com gestor e funcionário. Registre um pedido com dois produtos e confira que o estoque e os títulos só mudam no recebimento. Receba em duas ou mais etapas e confira a quantidade pendente, o saldo por localização e a soma dos títulos. Abra a mesma compra em duas sessões e confirme que uma conferência desatualizada exige recarga. Com a estrutura de auditoria nesse ambiente local, cancele um pedido sem recebimento e outro já recebido. Confira os responsáveis, motivos, estornos e títulos cancelados. Confira também a recusa quando o saldo no local for insuficiente ou houver pagamento sem estorno. Use uma identidade de funcionário para confirmar que somente a consulta está disponível.

## Vendas

Use **Consultar vendas** para pesquisar por identificação, cliente ou referência de faturamento, filtrar por situação e período e consultar itens, datas, estoque e contas a receber. Funcionários têm acesso de consulta e download de comprovantes. Gestores e administradores também podem registrar, confirmar, faturar e cancelar.

1. Em **Novo orçamento**, selecione um cliente ativo ou marque **Venda sem cliente identificado**. Adicione os itens com preço praticado, custo e desconto. O preço cadastrado é a referência inicial. O custo sugerido vem da última aquisição válida, líquido do desconto e arredondado ao centavo. Sem referência disponível, preencha o custo explicitamente.
2. Na consulta, confirme o orçamento como pedido. A confirmação registra a data. O estoque é conferido quando o pedido for faturado.
3. Em **Faturar**, selecione um local existente para cada item e clique em **Conferir disponibilidade**. Confira o saldo agregado, preencha a referência comercial se aplicável e o vencimento para vendas de valor positivo. A confirmação grava as saídas, a conta a receber e o faturamento juntos.
4. Consulte e baixe o **Comprovante comercial** em HTML para imprimir. Ele identifica a venda e a situação, usa o preço e o desconto históricos e omite custos. O comprovante é não fiscal e não comprova pagamento.
5. Para cancelar, confirme e informe a justificativa. A venda faturada devolve o estoque aos locais das saídas e cancela o título elegível. Recebimentos financeiros efetivos precisam ser estornados antes do cancelamento.

### Aplicação manual no Supabase

Em instalação existente com as permissões de Compras já aplicadas, execute no SQL Editor, com o papel administrador dos objetos, na seguinte ordem:

1. [vendas_cancelamento_proposta.sql](database/vendas_cancelamento_proposta.sql) acrescenta a auditoria e corrige a restrição que impedia orçamentos sem data de pedido. Pule este passo se a instalação já tiver a estrutura de Vendas atualizada.
2. [vendas_permissoes.sql](database/vendas_permissoes.sql) restringe somente Vendas e seus itens.
3. [vendas_verificar_permissoes.sql](database/vendas_verificar_permissoes.sql) mostra as permissões efetivas e os pré-requisitos de bloqueio. Confira o resultado antes de disponibilizar a nova versão.

Uma instalação nova usa [schema.sql](database/schema.sql), a configuração de `rauvotech_app` e [permissions.sql](database/permissions.sql), seguidos das verificações de Vendas e Compras. A migração de Vendas preserva cancelamentos antigos mesmo sem auditoria conhecida. Consulte o [modelo de dados](docs/modelo_dados.md#módulo-de-vendas) para o protocolo de bloqueios e os contratos de Ordens de Serviço e Financeiro.

### Testes de Vendas

Execute na raiz do repositório. Os cenários reais iniciam clusters PostgreSQL locais descartáveis com acesso restrito a `127.0.0.1`. Ajuste o caminho dos binários para a instalação local do PostgreSQL 17 ou superior.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m tests.integration.vendas_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
.\.venv\Scripts\python.exe -m tests.integration.compras_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
.\.venv\Scripts\python.exe -m tests.integration.estoque_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
```

Para validar pela interface em banco descartável, registre um orçamento com dois itens e confira a sugestão ou ausência de custo. Confirme o pedido e confira que saldos e títulos só mudam no faturamento. Use dois itens no mesmo produto e local para conferir a soma solicitada. Abra o comprovante como funcionário. Cancele a venda como gestor e confira o saldo devolvido, o título cancelado, os dados de auditoria e a marca de cancelamento no comprovante.
