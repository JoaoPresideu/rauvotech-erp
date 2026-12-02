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
| Tabelas existentes no esquema | `SELECT`, `INSERT` e `UPDATE` |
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
