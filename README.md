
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
Ambiente configurado, com controle de acesso e módulos de Cadastros, Estoque, Compras, Vendas, Ordens de Serviço e Financeiro implementados.

[Documentação técnica de autenticação e controle de acesso](docs/autenticacao.md)

[Documentação técnica do módulo de cadastros](docs/modelo_dados.md#módulo-de-cadastros)

[Documentação técnica do módulo de estoque](docs/modelo_dados.md#módulo-de-estoque)

## Execução segura dos testes

Na raiz do repositório, execute os testes unitários com `.\.venv\Scripts\python.exe -m tests.executar_unitarios`. O executor ativa `RAUVOTECH_MODO_TESTE=1` antes de descobrir os testes. Nesse modo, a conexão padrão falha antes de ler a configuração do Streamlit ou chamar o driver, inclusive em threads.

As cinco suítes de integração abaixo também ativam essa proteção no ponto de entrada compartilhado. Execute-as separadamente, em máquina local com PostgreSQL instalado, após revisão. Cada comando usa uma conexão explícita a um cluster descartável restrito a `127.0.0.1` e confirma seu diretório de dados. Mantenha o banco oficial isolado da execução e use um ambiente sem variáveis `PG*`.

## Diagnóstico de desempenho

O diagnóstico é desativado por padrão. Com `RAUVOTECH_DIAGNOSTICO=1`, cada execução registra conexões físicas bem-sucedidas, empréstimos, transações e chamadas explícitas a `execute` e `executemany`. A abertura física de uma conexão do pool é atribuída ao primeiro empréstimo, pois ocorre em outra thread. A espera pelo pool inclui a abertura quando o pedido aguarda uma conexão nova. Some apenas os tempos de espera e transação ao decompor a latência do empréstimo. A duração da transação inclui commit ou rollback. A limpeza de sessão ocorre antes do próximo empréstimo. Um lote `executemany` conta como uma chamada. A contagem exclui a limpeza do pool e comandos implícitos do driver. Os registros omitem SQL, parâmetros e dados dos usuários.

O app usa conexão direta por padrão. Após a revisão, `RAUVOTECH_POOL=1` habilita um pool por processo com zero conexões iniciais, até quatro conexões físicas, até oito pedidos em fila e 12 segundos para obter um empréstimo. Use um endpoint PostgreSQL direto ou um pooler em modo de sessão, com o login `rauvotech_app`. Reinicie o processo com `RAUVOTECH_POOL=0` para voltar à conexão direta e encerrar o pool anterior. Reinicie também após trocar credenciais do banco.

Após revisão, em ambiente com rede isolada e sem variáveis `PG*`, use o roteiro local com `AppTest`. Ele mantém `RAUVOTECH_MODO_TESTE=1`, usa identidade sintética e injeta apenas conexões explícitas ao cluster descartável. Preserva a sequência original do Financeiro com resumo, listagem, seleção de título e recebimento. Depois, mede a paginação do Estoque e o detalhe de uma venda com dois produtos distintos, um deles repetido.

```powershell
$env:RAUVOTECH_POOL = '0'
.\.venv\Scripts\python.exe -m tests.integration.desempenho --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
$env:RAUVOTECH_POOL = '1'
.\.venv\Scripts\python.exe -m tests.integration.desempenho --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
```

Cada execução marca uma amostra fria e três aquecidas no mesmo processo. Cada amostra usa uma cópia da base sintética inicial. Nas aquecidas, `SELECT 1` prepara um empréstimo antes da primeira operação medida. Na fria, a criação do título registra a primeira abertura. Os marcadores descrevem o aquecimento do cliente e do pool. Some as linhas de execução entre os marcadores de cada interação para contar reexecuções e comparar conexões, chamadas SQL e tempo total. Guarde as amostras individuais. Um p95 requer mais amostras que as quatro do roteiro padrão.

A abertura medida pelo roteiro inclui as verificações de isolamento do executor. A medição com `AppTest` cobre o servidor Streamlit e o banco local. Transporte, renderização no navegador e latência do ambiente implantado ficam fora da medição.

## Compras

Em **Compras**, pesquise pelo ID, fornecedor ou documento, filtre por situação e data de criação e selecione um pedido para consultar itens, responsáveis, entradas, estornos e contas a pagar. Funcionários têm acesso de consulta. Gestores e administradores também podem registrar, receber e cancelar pedidos.

1. Em **Nova compra**, selecione um fornecedor ativo, adicione os produtos com quantidade, custo histórico e desconto total de cada linha, confira o total e confirme o pedido. A confirmação guarda o cabeçalho e os itens em uma transação.
2. Em **Consultar compras**, abra o pedido e clique em **Preparar operações**. Informe as quantidades da entrega para cada item e a localização comum à operação. Quando o total líquido for positivo, informe o vencimento. Cada confirmação registra as entradas e reconhece a obrigação a pagar na mesma transação. Os descontos são rateados cumulativamente em centavos. O pedido fica parcialmente recebido até completar todos os itens.
3. Para cancelar, prepare a operação, confirme e informe a justificativa. O cancelamento integral preserva o pedido e estorna as entradas nas localizações originais. Títulos em aberto ou com liquidações integralmente estornadas são cancelados. Pagamentos ainda efetivos e saldo insuficiente bloqueiam toda a operação.

A revisão de recebimento invalida formulários antigos quando o histórico muda. Compras canceladas exibem as quantidades solicitadas e o histórico de entradas e estornos, com a coluna **Pendente** oculta. O Financeiro bloqueia e revalida o título antes de pagar ou estornar. [Contratos e ordem dos bloqueios](docs/modelo_dados.md#módulo-de-compras)

### Aplicação manual no Supabase

Em uma instalação **existente sem auditoria de Compras**, execute no SQL Editor com o papel proprietário ou administrador dos objetos, nesta ordem:

1. [compras_cancelamento_proposta.sql](database/compras_cancelamento_proposta.sql) adiciona os campos e as restrições, preservando o histórico. Pule este passo se a estrutura já tiver sido instalada.
2. [compras_permissoes.sql](database/compras_permissoes.sql) restringe apenas as concessões de Compras e Financeiro e verifica a proteção já existente de Estoque.
3. [compras_verificar_permissoes.sql](database/compras_verificar_permissoes.sql) lista os privilégios efetivos por papel, as colunas atualizáveis, a propriedade das tabelas e os pré-requisitos dos bloqueios. Aplique a versão da aplicação após conferir os resultados.

Em uma instalação **nova**, execute [schema.sql](database/schema.sql), configure o papel `rauvotech_app` conforme o projeto, execute [permissions.sql](database/permissions.sql) e rode a mesma verificação. O esquema novo já inclui auditoria obrigatória. Em instalações migradas, cancelamentos anteriores podem continuar sem responsável e motivo, pois esses dados não foram registrados. Novos cancelamentos exigem ambos.

### Testes de Compras

Execute na raiz do repositório em PowerShell. Indique os binários locais do PostgreSQL 17 ou superior no teste de integração.

```powershell
.\.venv\Scripts\python.exe -m tests.executar_unitarios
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
.\.venv\Scripts\python.exe -m tests.executar_unitarios
.\.venv\Scripts\python.exe -m tests.integration.vendas_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
.\.venv\Scripts\python.exe -m tests.integration.compras_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
.\.venv\Scripts\python.exe -m tests.integration.estoque_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
```

Para validar pela interface em banco descartável, registre um orçamento com dois itens e confira a sugestão ou ausência de custo. Confirme o pedido e confira que saldos e títulos só mudam no faturamento. Use dois itens no mesmo produto e local para conferir a soma solicitada. Abra o comprovante como funcionário. Cancele a venda como gestor e confira o saldo devolvido, o título cancelado, os dados de auditoria e a marca de cancelamento no comprovante.

## Ordens de Serviço

Funcionários podem pesquisar, consultar a trilha de atendimento e baixar o documento comercial em HTML. Gestores e administradores operam o fluxo completo. A atribuição como técnico mantém as permissões do perfil cadastrado.

`aberta → em_diagnostico → aguardando_aprovacao → em_execucao → concluida → entregue`

1. Abra uma OS com cliente ativo, equipamento e problema relatado. Série, técnico e diagnóstico podem ser preenchidos conforme a etapa. A abertura aceita uma OS sem itens e registra o operador autenticado e a data do banco.
2. Inicie o diagnóstico, salve o técnico ativo e o diagnóstico. Monte o orçamento com peças e serviços ativos. Confira os preços de referência, custos unitários e descontos totais por item. A sugestão para peças usa a última aquisição válida com desconto. Sem referência, informe o custo. Para serviços, informe a estimativa operacional, inclusive zero quando aplicável.
3. Envie para aprovação para gravar definitivamente os itens. Em caso de rejeição ou alteração comercial, cancele com justificativa e abra outra OS. Confirme a aprovação comunicada pelo cliente para iniciar a execução.
4. Na conclusão, selecione um local por peça e confira o saldo agregado. Uma OS só de serviços dispensa locais. Informe o vencimento se o total for positivo. A mesma transação reconhece o consumo das peças, gera uma conta a receber quando aplicável e registra a conclusão. Esta versão usa conferência na conclusão e trabalha com consumo integral.
5. Confirme a entrega com ou sem saldo financeiro aberto. Até a entrega, o cancelamento exige justificativa e confirmação. Se houver peças consumidas, confirme que voltaram fisicamente em condição de retornar ao estoque. O cancelamento de uma OS concluída exige título único compatível com o total positivo ou ausência de título quando o total é zero. Divergências precisam de revisão. Recebimentos efetivos precisam ser estornados antes.

O documento comercial está disponível em cada etapa e pode ser impresso a partir do HTML baixado. Mostra os valores históricos e usa os nomes dos cadastros atuais. Consulte os [contratos de integração, auditoria e BI](docs/modelo_dados.md#módulo-de-ordens-de-serviço).

### Aplicação manual

Em instalação existente, execute os scripts como administrador dos objetos na ordem abaixo.

1. [ordens_servico_migracao_proposta.sql](database/ordens_servico_migracao_proposta.sql) corrige a abertura, cria o histórico e acrescenta a auditoria de cancelamento.
2. [ordens_servico_permissoes.sql](database/ordens_servico_permissoes.sql) aplica as permissões da aplicação às três tabelas de OS.
3. [ordens_servico_verificar_permissoes.sql](database/ordens_servico_verificar_permissoes.sql) mostra privilégios efetivos por papel, tabela e coluna, além de bloqueios, sequência e integração com Estoque e Financeiro. O script aborta em caso de incompatibilidade.

Em instalação nova, execute [schema.sql](database/schema.sql), configure o papel `rauvotech_app`, execute [permissions.sql](database/permissions.sql) e rode o script de verificação. A migração avulsa preserva OS anteriores com lacunas de histórico ou de auditoria.

### Testes de Ordens de Serviço

```powershell
.\.venv\Scripts\python.exe -m tests.executar_unitarios
.\.venv\Scripts\python.exe -m tests.integration.ordens_servico_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
```

A integração cria um cluster em `127.0.0.1` e testa instalação nova, migração, permissões, rollback, estornos e disputa de estoque entre OS e entre OS e Vendas.

Para validar pela interface em ambiente local descartável, abra uma OS mista. Confira que orçamento e aprovação preservam os saldos. Conclua com dois itens da mesma peça no mesmo local e confira se a baixa corresponde à soma. Confira título, histórico e comprovante. Entregue uma OS com valor pendente e cancele outra após confirmar a recuperação das peças. Confira os estornos nos locais originais. Repita com uma OS apenas de serviços e valor zero. Entre como funcionário e confira a consulta e o download.

## Módulo Financeiro

O Financeiro reúne contas a pagar e a receber, movimentações, posição atual, fluxo de caixa por ocorrência e reconhecimento operacional por competência. As consultas incluem filtros, paginação e histórico auditável. Funcionários consultam os dados. Gestores e administradores também podem criar títulos avulsos, registrar pagamentos e recebimentos parciais ou integrais, estornar uma liquidação por inteiro e cancelar títulos avulsos sem liquidação efetiva.

Compras, Vendas e Ordens de Serviço geram seus próprios títulos e controlam o cancelamento comercial. Um título avulso pode ter cliente ou fornecedor ativo, conforme o tipo, ou ficar sem contraparte. Uma correção cadastral de título avulso é feita por cancelamento auditado e novo lançamento. Os contratos de saldo, bloqueio e competência estão descritos no [modelo de dados](docs/modelo_dados.md#módulo-financeiro).

Criar um avulso exige confirmação. Após o sucesso, a sessão substitui o formulário anterior. Um novo formulário confirmado pode registrar outro título com os mesmos dados. Se a conexão cair durante o commit, consulte a lista de lançamentos antes de repetir. A proteção vale para o formulário da sessão, sem garantia de idempotência transacional completa. O Financeiro registra movimentos operacionais e dispensa processamento bancário e conciliação.

O detalhe do título e a página exibida de movimentações usam o mesmo snapshot de leitura, inclusive para mostrar a revisão e identificar liquidações disponíveis para estorno.

O módulo usa as 16 tabelas do esquema atual. O script abaixo diagnostica permissões efetivas, inclusive as de `PUBLIC` e de papéis associados, e aborta se houver incompatibilidades. Ele pode ser revisado junto às concessões já aplicadas de `permissions.sql`. [Verificação de permissões](database/financeiro_verificar_permissoes.sql)

### Validação funcional do Financeiro

Use um ambiente local descartável para este roteiro.

1. Entre como gestor. Crie uma receita avulsa e uma despesa sem contraparte, com vencimentos diferentes. Confira a posição atual, o filtro de vencidos e o reconhecimento por competência. Confira que o caixa só muda após a liquidação.
2. Registre um recebimento parcial e um pagamento integral. Confira o histórico, os saldos e os sinais no resumo diário. Abra o mesmo título em duas sessões e tente confirmar a partir do histórico anterior após gravar em uma delas.
3. Estorne a liquidação com justificativa. Confira o movimento original e o vínculo do estorno. Após estornar as liquidações do avulso, cancele-o e inclua os cancelados na busca. Confira a auditoria e a permanência dos movimentos no caixa.
4. Compare títulos de Compras, Vendas e Ordens de Serviço com suas contrapartes e documentos. Teste o cancelamento no módulo de origem antes e depois de estornar o pagamento ou recebimento efetivo.
5. Entre como funcionário e confira as quatro áreas de consulta e a ausência de controles de gravação.

### Testes do Financeiro

O executor unitário ativa o bloqueio da conexão padrão, inclusive em threads. Execute com o modo de teste ativo.

```powershell
$env:RAUVOTECH_MODO_TESTE = '1'
.\.venv\Scripts\python.exe -m tests.executar_unitarios
```

A integração do Financeiro foi aprovada no commit `047b09d`. Os novos cenários do commit 12 aguardam revisão e execução local. Execute em ambiente com rede isolada, em um shell sem opções de conexão `PG*`. O executor inicia um PostgreSQL descartável em `127.0.0.1` com porta dinâmica, verifica o diretório de dados e encerra o cluster ao final. Ele usa conexões explícitas e fixtures locais.

```powershell
$env:RAUVOTECH_MODO_TESTE = '1'
.\.venv\Scripts\python.exe -m tests.integration.financeiro_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\18\bin'
```

Os cenários cobrem instalação nova, permissões, pagamentos e recebimentos parciais e integrais, liquidações e estornos concorrentes, cancelamento comercial, rollback, imutabilidade e efeitos de caixa de estornos em outro período. A preparação inclui também concessões indevidas temporárias a `PUBLIC` e a papéis associados, além de históricos inconsistentes inseridos após os cenários válidos.
