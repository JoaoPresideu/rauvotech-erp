# Modelo de dados do RauvoTech ERP

O esquema `rauvotech` reúne 15 tabelas no PostgreSQL. O DDL inicial cria os objetos em uma única transação. Cada tabela usa uma chave primária interna `BIGINT` gerada por identidade. As chaves estrangeiras mantêm os vínculos entre cadastros, operações e movimentos.

## Versão do PostgreSQL

A versão de referência é PostgreSQL 17.12, utilizada no ambiente oficial do Supabase. O DDL foi revisado contra a documentação da série 17, incluindo as colunas geradas com `STORED`, as colunas de identidade e as chaves estrangeiras compostas. A execução em PostgreSQL 18 foi preliminar. A confirmação em execução depende de aplicar o DDL em uma instância descartável do PostgreSQL 17.12 e verificar a criação das 15 tabelas e os privilégios de acesso.

[Documentação de CREATE TABLE no PostgreSQL 17](https://www.postgresql.org/docs/17/sql-createtable.html) · [Notas da versão 17.12](https://www.postgresql.org/docs/17/release-17-12.html)

## Entidades

| Entidade | Dados e relacionamentos |
| --- | --- |
| `usuarios` | Pessoas autorizadas a operar o ERP. E-mail normalizado e único, identificador Google `sub` opcional e único, perfil e estado ativo. |
| `clientes` | Pessoas ou empresas atendidas. Podem estar vinculadas a vendas, ordens de serviço e contas a receber avulsas. |
| `fornecedores` | Pessoas ou empresas fornecedoras. Podem estar vinculadas a compras e contas a pagar avulsas. |
| `categorias` | Classificação de produtos. O nome é único, considerando maiúsculas, minúsculas e espaços nas extremidades como equivalentes. |
| `produtos` | Cadastro por SKU, com categoria obrigatória, preço de referência e estoque mínimo. |
| `servicos` | Catálogo de serviços com descrição e preço de referência. |
| `compras` | Pedido a um fornecedor, identificado pelo usuário responsável. Registra recebimento parcial, conclusão do recebimento ou cancelamento. |
| `itens_compra` | Produto, quantidade, custo unitário histórico, desconto e total da linha. Um item pode ter várias entradas de estoque. |
| `vendas` | Orçamento que pode avançar para pedido, faturamento ou cancelamento. Registra os marcos do processo e admite venda sem cliente identificado. |
| `itens_venda` | Produto, quantidade, preço e custo unitários históricos, desconto e total da linha. Pode originar saídas de estoque. |
| `ordens_servico` | Atendimento de um cliente, com responsável pela abertura, técnico opcional, equipamento, número de série, problema, diagnóstico, situação e datas. |
| `itens_ordem_servico` | Peça ou serviço, com quantidade, preço, custo histórico e desconto. Somente itens de peça podem originar saídas de estoque. |
| `movimentacoes_estoque` | Entradas, saídas, ajustes de inventário e estornos por produto e localização, com usuário, data de ocorrência e de registro. |
| `lancamentos_financeiros` | Contas a pagar e a receber, com valor, competência e vencimento. Podem ser avulsas ou vinculadas a compra, venda ou ordem de serviço. |
| `movimentacoes_financeiras` | Liquidações parciais ou integrais e seus estornos, com valor, meio, usuário e datas. Cada movimento pertence a um lançamento. |

## MER

```mermaid
erDiagram
    categorias ||--o{ produtos : classifica
    fornecedores ||--o{ compras : fornece
    usuarios ||--o{ compras : registra
    compras ||--o{ itens_compra : contem
    produtos ||--o{ itens_compra : comprado
    clientes o|--o{ vendas : compra
    usuarios ||--o{ vendas : registra
    vendas ||--o{ itens_venda : contem
    produtos ||--o{ itens_venda : vendido
    clientes ||--o{ ordens_servico : solicita
    usuarios ||--o{ ordens_servico : abre
    usuarios o|--o{ ordens_servico : atende
    ordens_servico ||--o{ itens_ordem_servico : contem
    produtos o|--o{ itens_ordem_servico : peca
    servicos o|--o{ itens_ordem_servico : executado
    produtos ||--o{ movimentacoes_estoque : movimentado
    usuarios ||--o{ movimentacoes_estoque : registra
    itens_compra o|--o{ movimentacoes_estoque : entrada
    itens_venda o|--o{ movimentacoes_estoque : saida
    itens_ordem_servico o|--o{ movimentacoes_estoque : consumo
    movimentacoes_estoque o|--o| movimentacoes_estoque : estorna
    compras o|--o{ lancamentos_financeiros : gera
    vendas o|--o{ lancamentos_financeiros : gera
    ordens_servico o|--o{ lancamentos_financeiros : gera
    clientes o|--o{ lancamentos_financeiros : devedor_avulso
    fornecedores o|--o{ lancamentos_financeiros : credor_avulso
    usuarios ||--o{ lancamentos_financeiros : registra
    usuarios o|--o{ lancamentos_financeiros : cancela
    lancamentos_financeiros ||--o{ movimentacoes_financeiras : liquida
    usuarios ||--o{ movimentacoes_financeiras : registra
    movimentacoes_financeiras o|--o| movimentacoes_financeiras : estorna
```

Os vínculos opcionais do diagrama têm restrições adicionais. Um item de ordem de serviço possui exatamente uma referência de produto ou serviço. Uma movimentação original de estoque tem origem no item da compra, venda ou ordem de serviço, conforme o tipo. Ajustes têm motivo obrigatório e podem guardar a quantidade contada. Uma conta admite até uma origem ou contraparte avulsa, compatível com o tipo a pagar ou a receber.

## Histórico, saldos e consistência

- **Cadastros.** O campo `ativo` permite inativação sem perder referências. As chaves estrangeiras com `ON DELETE RESTRICT` impedem a exclusão de registros referenciados. Cadastros sem vínculos podem ser excluídos pela rotina autorizada. A aplicação atualiza `atualizado_em` ao editar um cadastro. Os documentos de clientes e fornecedores são opcionais, únicos por tabela e armazenados sem pontuação. O DDL valida o formato.
- **Valores.** O domínio monetário deriva de `NUMERIC(14,2)` e aceita valores finitos e não negativos. Quantidades de itens são inteiras positivas. Cada linha calcula o total a partir da quantidade, do valor unitário histórico e do desconto. Uma venda ou ordem de serviço guarda o custo unitário praticado para futura apuração de margem.
- **Estoque.** O saldo de cada produto e localização é a soma de entradas e ajustes de entrada, deduzidas as saídas e ajustes de saída. As entradas vinculadas a itens de compra registram cada recebimento parcial. Estornos referenciam uma movimentação original única, preservam produto, localização e quantidade, e invertem seu sentido. O código da localização é armazenado em maiúsculas.
- **Financeiro.** Um lançamento vinculado herda a contraparte da operação de origem. Vários lançamentos podem representar parcelas. O valor liquidado corresponde à soma das liquidações deduzida dos estornos do título. O saldo em aberto é a diferença entre o valor do título e o total liquidado. Estornos são integrais por movimentação. O fluxo de caixa usa as datas de ocorrência das liquidações e dos estornos. Liquidações de contas a pagar são saídas e as de contas a receber são entradas. Cada estorno inverte o sentido correspondente.
- **Temporalidade.** As datas usam `TIMESTAMPTZ`. Os cabeçalhos guardam a situação atual, o usuário responsável e as datas dos marcos previstos. Os movimentos guardam o responsável e distinguem a ocorrência do registro. O acompanhamento de cada transição intermediária de status exigirá uma trilha de eventos adicional se essa granularidade for necessária.

O SQL valida propriedades de cada linha, referências e estornos. Regras entre múltiplas linhas, como saldo suficiente, limite de recebimento, limite de liquidação, transições de situação e exigência de itens ao finalizar um documento, pertencem às transações dos módulos operacionais. Cada operação integrada deve gravar cabeçalho, itens e movimentos relacionados na mesma transação. Para evitar concorrência sobre os mesmos saldos, a rotina deve bloquear os produtos, itens ou títulos envolvidos antes de recalcular quantidades e valores. Ao envolver vários registros do mesmo tipo, os bloqueios devem seguir uma ordem estável.

O BI pode usar as datas de faturamento, competência, vencimento e ocorrência, junto com as chaves de produto, categoria e origem. Os índices cobrem as referências, as consultas por situação e período e os filtros de estoque e financeiro.

## Acesso ao banco

O arquivo [`database/permissions.sql`](../database/permissions.sql) define, em uma transação, os privilégios diretos da conta dedicada `rauvotech_app`. O papel e os objetos do esquema já existem. O script substitui as concessões diretas nos objetos abrangidos pelas seguintes permissões.

| Objeto | Privilégios de `rauvotech_app` |
| --- | --- |
| Banco `postgres` | `CONNECT` |
| Esquema `rauvotech` e domínio `rauvotech.valor_monetario` | `USAGE` |
| Tabelas existentes no esquema, exceto as seis linhas seguintes | `SELECT`, `INSERT` e `UPDATE` |
| `itens_compra` | `SELECT` e `INSERT` |
| `itens_venda` | `SELECT` e `INSERT` |
| `vendas` | `SELECT`, `INSERT` e `UPDATE` em `situacao`, `pedido_em`, `faturada_em`, `referencia_faturamento`, `cancelada_em`, `cancelada_por` e `motivo_cancelamento` |
| `compras` | `SELECT`, `INSERT` e `UPDATE` em `situacao`, `recebida_em`, `cancelada_em`, `cancelada_por` e `motivo_cancelamento` |
| `lancamentos_financeiros` | `SELECT`, `INSERT` e `UPDATE` em `cancelado_em`, `cancelado_por` e `motivo_cancelamento` |
| `movimentacoes_estoque` e `movimentacoes_financeiras` | `SELECT` e `INSERT` |
| `clientes`, `fornecedores`, `categorias`, `produtos` e `servicos` | `DELETE`, sujeito às chaves estrangeiras |
| Sequências existentes no esquema | `USAGE` e `SELECT` |

As restrições de `PUBLIC`, `anon` e `authenticated` estabelecidas pelo esquema continuam em vigor. A conta da aplicação opera sem propriedade dos objetos, sem atributos administrativos e sem associação a papéis que ampliem o acesso previsto. O script atua sobre concessões diretas e cobre as tabelas e sequências existentes no momento da execução.

A exclusão direta de usuários e registros transacionais fica fora das permissões da aplicação. Cadastros referenciados podem ser inativados. Os módulos registram correções de movimentações por estorno para preservar o histórico.

Os perfis `administrador`, `gestor` e `funcionario` representam permissões da aplicação. O fluxo de entrada valida o cadastro ativo e fornece a identidade autorizada aos módulos. [Documentação da autenticação](autenticacao.md)

## Camada Python

`database.connection.transaction()` abre uma conexão Psycopg a partir de `st.secrets["database"]`. O bloco confirma a transação ao sair com sucesso, reverte em caso de exceção e encerra a conexão. Falhas de configuração ou abertura geram `DatabaseConnectionError` com mensagem genérica. Erros de SQL são propagados para tratamento no módulo que executou a operação.

```python
from database.connection import transaction

with transaction() as conexao:
    produto = conexao.execute(
        "SELECT id, nome FROM rauvotech.produtos WHERE id = %s",
        (produto_id,),
    ).fetchone()
```

## Módulo de cadastros

A página `Cadastros` oferece formulários e listas paginadas de clientes, fornecedores, categorias, produtos e serviços. A busca por texto ignora maiúsculas e minúsculas e o filtro de situação separa ativos e inativos. Em cada página, é possível selecionar um registro e consultar suas datas. Novos vínculos de produtos exigem categoria ativa, verificada na mesma transação com bloqueio compartilhado. A edição de um produto pode manter a categoria inativa já vinculada.

| Operação | Funcionário | Gestor | Administrador |
| --- | --- | --- | --- |
| Consultar, pesquisar e selecionar | Sim | Sim | Sim |
| Criar, editar, inativar e reativar | — | Sim | Sim |
| Excluir definitivamente após confirmação | — | — | Sim |

- `modules/cadastros.py` contém a página Streamlit. `services/cadastros.py` verifica permissões com a identidade autorizada entregue por `app.py`, valida os dados e traduz erros do banco. `database/cadastros.py` usa `transaction()` e parâmetros do Psycopg para os valores, com tabelas e colunas limitadas ao catálogo do módulo.
- Documentos opcionais seguem o formato do esquema, com pontuação removida e letras em maiúsculas. A aplicação verifica o formato, sem consultar cadastros externos nem calcular dígitos verificadores. E-mail e telefone são opcionais. Valores monetários entram como `Decimal`, com até duas casas decimais. O estoque mínimo é um parâmetro de reposição.
- Os formulários de alteração usam `atualizado_em` como versão. O `UPDATE` ou `DELETE` exige a versão exibida e informa conflito quando uma alteração concorrente ocorre durante a operação. Quando o rerun já encontra uma versão mais nova, o Streamlit recria o formulário com os valores atuais. O PostgreSQL gera as datas iniciais e `criado_em` é preservado.
- A exclusão definitiva exige confirmação e é bloqueada pelas chaves estrangeiras `ON DELETE RESTRICT` quando houver vínculos. A inativação mantém a linha e suas referências, inclusive para relatórios históricos. Cadastros inativos continuam sujeitos às restrições de unicidade.
- Os próximos módulos devem usar os IDs de cadastro, oferecer registros ativos nas seleções para novas operações e aceitar referências inativas ao consultar o histórico. Preço de cadastro é referência. Preço e custo praticados pertencem aos itens de cada operação. O saldo de estoque depende de `movimentacoes_estoque`; o cadastro grava somente o estoque mínimo.
- O esquema registra situação e datas dos cadastros. Se houver requisito futuro de auditar o responsável por cada edição ou recuperar valores anteriores, será necessária uma trilha de auditoria específica.

Execute `python -m unittest discover -s tests -v` para testar os formulários, permissões, validações e consultas sem acesso ao Supabase.

## Módulo de estoque

`modules/estoque.py` apresenta saldos, histórico, ajustes manuais e inventário. `services/estoque.py` verifica permissões e aplica as regras de movimentação. `database/estoque.py` executa as consultas e os `INSERT`s parametrizados. Administrador, gestor e funcionário podem consultar. Administrador e gestor também podem registrar ajustes, conferir inventário e estornar ajustes. O responsável vem do `id` da identidade autorizada.

O saldo por produto ou por localização soma `entrada` e `ajuste_entrada` e subtrai `saida` e `ajuste_saida`, incluindo os estornos com seu sinal inverso. A comparação com o estoque mínimo usa o saldo total do produto. Produtos sem movimentação aparecem com saldo zero. A busca abrange nome, SKU e categoria. Produtos inativos podem ser consultados, inclusive no histórico, e aceitam estorno de movimentos anteriores. O histórico apresenta os IDs de origem, o responsável e as datas de ocorrência e registro com seu deslocamento de fuso horário.

- Ajustes manuais exigem código de localização, quantidade inteira positiva e justificativa. Somente operações comerciais vinculadas a um item podem gerar `entrada` ou `saida`. O módulo de estoque não cria documentos comerciais ou lançamentos financeiros.
- O inventário compara a contagem com o saldo da posição. A quantidade de movimentos da posição identifica a versão consultada. Se a versão mudar, o operador precisa atualizar a consulta e refazer a conferência. Uma diferença gera um ajuste com `quantidade_contada`. Uma contagem igual ao saldo confirma a posição na interface. O modelo exige movimento de quantidade positiva e não guarda essa conferência sem diferença.
- O estorno é integral e gera uma nova linha com `estorno_de_id`, motivo e sentido inverso, no mesmo produto e local. O histórico original permanece disponível. Um ajuste só pode ser estornado uma vez. Estornos comerciais são de responsabilidade da operação de origem.
- A localização é um código de texto normalizado em maiúsculas, sem espaços nas extremidades. Códigos existentes aparecem no seletor. Um novo código passa a constar após seu primeiro movimento. O esquema não tem catálogo de locais, portanto códigos digitados devem corresponder à localização física pretendida.

### Concorrência e integrações comerciais

A transação usa `READ COMMITTED`. O serviço obtém `FOR NO KEY UPDATE` na linha do produto e, em uma instrução posterior, recalcula o saldo do local com um snapshot novo. A gravação só prossegue se a posição resultante for não negativa. O bloqueio dura até o commit ou rollback e serializa gravações do mesmo produto em qualquer localização. Os estornos verificam novamente se há estorno prévio após obter o bloqueio. Os fluxos próprios do módulo usam `database.connection.transaction()`.

Compras, vendas e ordens de serviço devem chamar `services.estoque.registrar_movimento_comercial(conexao, usuario, origem, item_id, produto_id, localizacao, quantidade)` passando a conexão da operação. Para estornos, use `estornar_movimento_comercial(conexao, usuario, movimento_id, motivo)` na mesma transação. Se a operação tocar vários produtos, chame `bloquear_produtos(conexao, ids)` com todos os IDs antes de gravar qualquer movimento. O bloqueio segue ordem crescente de ID. Propague falhas para que o contexto de transação reverta cabeçalho, itens e movimentos juntos. Os chamadores ainda devem validar a situação do documento, o vínculo de cada item ou estorno e os limites de recebimento e baixa.

A proteção do saldo pressupõe que todas as gravações sigam esse protocolo. O privilégio de `INSERT` permite que gravações SQL diretas contornem a verificação de saldo e o bloqueio do serviço. Os módulos devem usar o serviço de estoque. Em caso de falha de comunicação após uma gravação, confira o histórico antes de repetir a solicitação. O esquema atual não fornece chave de idempotência para ajustes manuais. Os campos de data continuam em `TIMESTAMPTZ`. O PostgreSQL mantém o instante em UTC e a sessão determina o fuso usado na apresentação.

Para aplicar a restrição de escrita em instalações existentes, execute manualmente [estoque_permissoes.sql](../database/estoque_permissoes.sql) com o papel que administra os privilégios da tabela. O script afeta somente as concessões de `movimentacoes_estoque` para `rauvotech_app` e aborta se detectar privilégios de mutação residuais ou propriedade acessível por outro papel. Nesse caso, examine a origem do acesso antes de revogá-lo. Use [estoque_verificar_permissoes.sql](../database/estoque_verificar_permissoes.sql) para conferir os privilégios efetivos, inclusive `UPDATE` por coluna, e o acesso necessário ao bloqueio de produtos.

Para rastrear também conferências de inventário sem diferença, seria necessária uma entidade própria para registrar produto, localização, quantidade contada, responsável e instante. A tabela atual continua sendo o histórico das variações de saldo.

### Teste explícito de integração no Windows

Execute a partir da raiz do repositório em um PowerShell com binários locais do PostgreSQL 17 ou superior. Ajuste a versão no caminho se a instalação local estiver em outro diretório.

```powershell
.\.venv\Scripts\python.exe -m tests.integration.estoque_concorrencia --pg-bin 'C:\Program Files\PostgreSQL\17\bin'
```

O teste cria um cluster novo em uma pasta temporária, com porta dinâmica restrita a `127.0.0.1` e autenticação `trust` somente para esse cluster local. Ele recusa configurações `PG*` no ambiente, não recebe DSN e verifica o diretório de dados de cada conexão antes de executar SQL. Use uma máquina local controlada. O script encerra o servidor e remove apenas a pasta descartável. Se o encerramento falhar, a pasta é preservada. O teste fica fora do `unittest discover`.

O cenário inicializa 10 unidades em uma localização de um produto de teste. Duas conexões independentes registram saídas de 7 unidades. O teste confirma que a segunda ficou bloqueada enquanto a primeira mantinha a transação aberta. Após o commit, a segunda deve receber erro de saldo, deixando 3 unidades e apenas uma saída no histórico. O script também confirma que `UPDATE`, `DELETE` e `TRUNCATE` são negados ao papel da aplicação após cada roteiro de permissões.

## Módulo de Compras

A página Streamlit em `modules/compras.py` recebe o `UsuarioAutorizado` de `app.py`. `services/compras.py` aplica permissões, valida dados e delimita transações. `database/compras.py` recebe a conexão do chamador e usa SQL parametrizado. Funcionários consultam. Gestores e administradores também registram, recebem e cancelam. O serviço oferece cancelamento integral como correção comercial e preserva os documentos.

### Pedido e histórico

O pedido começa em `pedido`, com um fornecedor e pelo menos um item ativo. A criação bloqueia o fornecedor com `FOR SHARE` e bloqueia os produtos com o serviço de Estoque, revalidando os cadastros na transação. A quantidade é um inteiro positivo e custo e desconto são monetários. O PostgreSQL calcula o total da linha. O pedido guarda o custo praticado, o desconto, a quantidade e a identidade do operador. Estoque e contas a pagar passam a refletir a compra no recebimento.

A listagem usa paginação por ID decrescente. Datas de criação inicial e final são inclusivas no calendário de Fortaleza (UTC−03). O detalhe lê cabeçalho, itens, movimentos e títulos no mesmo snapshot. Fornecedores e produtos inativos seguem disponíveis para histórico. Um fornecedor inativado após a criação pode ter seus pedidos existentes recebidos. Um produto inativo impede novas entradas dos itens que o usam e continua apto ao estorno de entradas anteriores, conforme Estoque. As quantidades recebidas exibidas são líquidas de estorno. O histórico retém as entradas brutas, estornos, datas, locais, operadores e vínculos para análise.

### Recebimento e reconhecimento financeiro

O serviço inicia uma transação `READ COMMITTED`, bloqueia a compra com `FOR UPDATE`, lê os itens e recalcula o saldo do pedido a partir dos movimentos comerciais e seus estornos. Compara a contagem de movimentos com a revisão da conferência. O histórico de acréscimo torna a revisão monotônica. O cabeçalho bloqueado serializa alterações concorrentes e a situação é revalidada na mesma transação. Em seguida, bloqueia os produtos envolvidos em ordem crescente e usa `registrar_movimento_comercial` com origem `compra`. O mesmo recebimento usa uma localização para todos os itens informados. A conclusão preenche `recebida_em`; o recebimento parcial deixa a data nula.

Para cada item, o desconto acumulado é o desconto contratado multiplicado pela quantidade recebida acumulada e dividido pela quantidade pedida. O acumulado é arredondado ao centavo com `ROUND_HALF_UP`. A operação deduz do bruto a diferença entre o acumulado anterior e o novo. Com quantidades completas, a soma dos títulos corresponde exatamente ao total líquido do pedido. O módulo exige vencimento para uma operação positiva e usa a data informada à meia-noite no calendário de Fortaleza. A competência registra o instante do recebimento. Cada operação positiva insere um `a_pagar` com `compra_id`, cuja contraparte é o fornecedor da compra. Operações de zero somente movimentam estoque. Divida operações acima de R$ 999.999.999.999,99 em recebimentos menores. Pagamentos serão registrados por liquidações no futuro Financeiro.

Entradas, título e situação são atômicos. O título se vincula ao pedido. O esquema atual não tem identificador próprio de lote de recebimento que vincule diretamente suas entradas ao título correspondente. Para esse vínculo no BI, seria necessária evolução da modelagem.

### Cancelamento, bloqueios e permissões

A ordem para operações que cruzam módulos é **documento de origem → produtos em ordem crescente de ID → títulos em ordem crescente de ID**. Recebimentos inserem um novo título depois de bloquear os produtos. Cancelamentos bloqueiam títulos existentes com `FOR UPDATE` e, em consulta posterior, recalculam o valor efetivamente liquidado. Qualquer liquidação sem estorno bloqueia a operação, mesmo em um título previamente cancelado. Os estornos de estoque usam a conexão da compra e são integrais por movimento. A checagem de saldo ocorre por produto e localização. A falha de um estorno desfaz todos os efeitos dessa operação. Títulos elegíveis registram data, usuário e justificativa. Compras integralmente recebidas preservam a data de recebimento após o cancelamento.

Em compras canceladas, o detalhe oculta a coluna de pendências. O serviço continua calculando a quantidade líquida para conferir a integridade do histórico. A quantidade solicitada, o custo e o desconto dos itens, as entradas originais e seus estornos permanecem disponíveis.

### Instalação e verificação

- **Instalação anterior à auditoria.** Execute manualmente no SQL Editor, com o papel administrador dos objetos, primeiro [compras_cancelamento_proposta.sql](../database/compras_cancelamento_proposta.sql), depois [compras_permissoes.sql](../database/compras_permissoes.sql) e por último [compras_verificar_permissoes.sql](../database/compras_verificar_permissoes.sql). A migração adiciona `cancelada_por` (FK para usuários) e `motivo_cancelamento`, com preenchimento conjunto e motivo não vazio. A restrição `NOT VALID` aceita cancelamentos legados sem auditoria e exige os dois campos em novas gravações. Valide-a posteriormente somente se houver dados comprovados para todos os cancelamentos legados. Se os campos estiverem ausentes, o serviço informa o pré-requisito e reverte a operação.
- **Instalação nova.** Execute [schema.sql](../database/schema.sql) e, com o papel da aplicação configurado, [permissions.sql](../database/permissions.sql). Execute também [compras_verificar_permissoes.sql](../database/compras_verificar_permissoes.sql). A restrição de auditoria já nasce validada. A migração avulsa é exclusiva de instalações anteriores.
- **Resultado esperado.** Para `rauvotech_app`, as cinco tabelas devem permitir leitura e inserção, com as listas de colunas atualizáveis conforme a tabela de privilégios acima. Para o papel da aplicação e seus papéis associados, `UPDATE` de tabela, `DELETE`, `TRUNCATE`, propriedade e superusuário devem aparecer como falsos. A consulta inclui acesso efetivo de `PUBLIC` e papéis associados, inclusive os que exigem `SET ROLE`. A segunda consulta deve indicar quatro bloqueios disponíveis.
- **Concessões para bloqueio.** O PostgreSQL exige `SELECT` e privilégio de `UPDATE` em pelo menos uma coluna da tabela para `FOR UPDATE`, `FOR NO KEY UPDATE` ou `FOR SHARE`. As colunas de situação e auditoria de compras e títulos atendem ao requisito, assim como as permissões já existentes em fornecedores e produtos. O script avulso remove concessões diretas de atualização por tabela e coluna nas quatro tabelas de Compras e Financeiro, preserva a proteção de Estoque e aborta se detectar escrita proibida residual ou propriedade acessível, para revisão da origem do acesso.

As restrições de SQL protegem custos, quantidades e movimentos históricos contra atualização direta pelo papel da aplicação. A consistência entre linhas e as transições nas colunas permitidas ainda dependem dos serviços e do protocolo de bloqueios. O modelo de recebimento continua com uma localização por operação e sem vínculo direto de lote entre entradas e título.

Vendas deve usar os contratos de estoque e preservar os vínculos e valores históricos nos itens. Financeiro deve bloquear o título antes de calcular saldo, liquidar ou estornar, conferir seu estado após o bloqueio e rejeitar operações em títulos cancelados. Se precisar tocar o documento ou estoque, deve respeitar a ordem global de bloqueios. A contraparte de um título de compra deve vir do fornecedor do documento. Os testes unitários e o comando explícito para integração local estão no [README](../README.md#testes-de-compras).

## Módulo de Vendas

A página `modules/vendas.py` recebe o `UsuarioAutorizado` de `app.py`. `services/vendas.py` valida os perfis e controla o fluxo em transações. `database/vendas.py` usa SQL parametrizado na conexão do chamador. A leitura detalhada usa um snapshot `REPEATABLE READ READ ONLY` para cabeçalho, itens, movimentos e títulos. A lista pagina por ID decrescente, com busca por ID, cliente ou referência e filtro pelo período de criação no calendário de Fortaleza (UTC−03). Clientes e produtos inativos continuam visíveis nos documentos históricos.

### Orçamento, pedido e custo histórico

O orçamento é criado com itens válidos na mesma transação. Cliente e produtos escolhidos precisam estar ativos no registro. O cliente é opcional e a associação existente pode seguir para pedido e faturamento se o cadastro tiver sido inativado. Produtos inativos bloqueiam o faturamento e continuam aptos a estorno. O orçamento guarda o preço praticado, o custo confirmado, a quantidade e o desconto por item. O total da linha é gerado pelo PostgreSQL. O pedido registra a confirmação e sua data. Estoque e financeiro passam a refletir a venda no faturamento. O fluxo dispensa reserva física e correções do documento gravado ocorrem por cancelamento e novo orçamento.

Para sugerir custo, Vendas busca o último movimento de entrada de compra do produto por `ocorrida_em` decrescente e desempata pelo ID decrescente. Entradas estornadas e compras canceladas ficam fora da seleção. Divide o valor líquido do item da compra (quantidade contratada × custo unitário − desconto total) pela quantidade contratada. Arredonda o resultado ao centavo com `Decimal` e `ROUND_HALF_UP`. O operador confirma ou altera esse custo. Sem aquisição válida, o preenchimento é obrigatório e um valor zero só é aceito quando explicitamente informado. A referência é comercial. Ela não identifica o lote vendido e o ERP não apura custo contábil por FIFO ou média ponderada.

### Faturamento e cancelamento

O faturamento é integral e usa `READ COMMITTED`. A venda é bloqueada com `FOR UPDATE` e deve continuar em `pedido`. O serviço confere o marco do pedido e revalida os itens. Bloqueia todos os produtos em ordem crescente pelo serviço de Estoque, valida que estão ativos e agrupa as quantidades por produto e localização. Cada posição compara o saldo disponível e a contagem de movimentos com o snapshot da conferência. Uma alteração no estoque invalida a conferência mesmo quando ainda há saldo. O serviço registra cada saída com origem `venda` e a conexão da transação. Um total positivo gera um único `a_receber` do valor líquido, com `venda_id`, sem contraparte avulsa. Vencimento é obrigatório nesse caso e corresponde à meia-noite de Fortaleza na data escolhida. A data de competência corresponde à geração do título no faturamento. A falha de qualquer etapa reverte as saídas, o título e o status.

Cancelamentos exigem confirmação e justificativa. Orçamento e pedido sem faturamento são cancelados sem efeitos de estoque ou financeiro. Em vendas faturadas, o serviço valida os vínculos das saídas, bloqueia os produtos e então os títulos. A liquidação líquida é recalculada após o bloqueio. Havendo recebimento financeiro efetivo, o cancelamento é recusado. Quando elegível, estorna as saídas ainda abertas nos locais originais e cancela títulos abertos na mesma transação. O movimento original, o título, os itens e as datas de pedido e faturamento são preservados. Uma venda legada faturada com histórico de saídas inconsistente exige revisão antes do cancelamento.

### Comprovante e responsabilidades

O comprovante comercial não fiscal é exibido e baixado em HTML imprimível. Inclui situação, referência, cliente quando identificado, data de faturamento, produtos, quantidades, preços, descontos e total. Omite custo e margem e informa que não comprova pagamento. Vendas faturadas e depois canceladas continuam consultáveis com a situação de cancelamento em destaque.

Nomes, SKU e identificação de cadastros são consultados nos registros atuais. Valores e quantidades vêm dos itens históricos. O cabeçalho guarda o autor do orçamento e a data da confirmação do pedido. A confirmação do pedido não tem campo próprio de responsável. O operador do faturamento é identificado nas saídas comerciais quando há um único responsável identificável, inclusive em vendas de valor zero. O cancelamento registra operador, data e motivo na venda.

### Instalação, permissões e próximos módulos

Para instalações existentes com a estrutura de Compras já atualizada, aplique manualmente [vendas_cancelamento_proposta.sql](../database/vendas_cancelamento_proposta.sql), [vendas_permissoes.sql](../database/vendas_permissoes.sql) e [vendas_verificar_permissoes.sql](../database/vendas_verificar_permissoes.sql), nessa ordem. A migração acrescenta a FK de `cancelada_por` e a justificativa obrigatória para cancelamentos novos, com `NOT VALID` para preservar os cancelamentos anteriores. Também substitui `vendas_check1`, que exigia data de pedido até em orçamentos. A nova restrição exige que um faturamento informado tenha data de pedido igual ou anterior. O script pressupõe o nome da restrição do esquema anterior do projeto. Em um banco novo, a restrição já é validada em [schema.sql](../database/schema.sql). Configure o papel e execute [permissions.sql](../database/permissions.sql), seguido da verificação.

A consulta de verificação indica `SELECT` e `INSERT` para Vendas e itens, `UPDATE` por coluna apenas para os campos permitidos em Vendas e os quatro pré-requisitos de bloqueio. O script avulso revoga concessões diretas de tabela e coluna, verifica o acesso efetivo de `PUBLIC` e dos papéis associados e aborta em caso de escrita proibida, propriedade ou superusuário. As permissões de Compras, Estoque e Financeiro permanecem aplicáveis. A consistência entre tabelas depende de todos os escritores usarem os serviços.

Ordens de Serviço deve repassar a conexão da própria transação para as operações de Estoque e validar a origem de cada movimento e estorno. Operações que atravessam módulos bloqueiam **documento → produtos por ID → títulos por ID**. Financeiro deve bloquear e revalidar o título antes de liquidar ou estornar, rejeitar liquidação em títulos cancelados e respeitar a ordem global se também precisar tocar o documento. A contraparte de uma conta vinculada a venda é obtida na própria venda, quando identificada. Os comandos de teste e o roteiro manual estão no [README](../README.md#testes-de-vendas).
