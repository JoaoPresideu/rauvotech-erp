BEGIN;

CREATE SCHEMA rauvotech;
REVOKE ALL ON SCHEMA rauvotech FROM PUBLIC;
SET LOCAL search_path = pg_catalog, rauvotech;

CREATE DOMAIN rauvotech.valor_monetario AS NUMERIC(14, 2)
    CHECK (VALUE >= 0 AND VALUE < 'Infinity'::NUMERIC);

CREATE TABLE rauvotech.usuarios (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome TEXT NOT NULL CHECK (btrim(nome) <> ''),
    email TEXT NOT NULL UNIQUE CHECK (email = lower(btrim(email)) AND position('@' IN email) > 1),
    google_sub TEXT UNIQUE CHECK (btrim(google_sub) <> ''),
    perfil TEXT NOT NULL CHECK (perfil IN ('administrador', 'gestor', 'funcionario')),
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE rauvotech.clientes (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome TEXT NOT NULL CHECK (btrim(nome) <> ''),
    documento TEXT UNIQUE CHECK (documento ~ '^([0-9]{11}|[0-9A-Z]{12}[0-9]{2})$'),
    email TEXT,
    telefone TEXT,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE rauvotech.fornecedores (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome TEXT NOT NULL CHECK (btrim(nome) <> ''),
    documento TEXT UNIQUE CHECK (documento ~ '^([0-9]{11}|[0-9A-Z]{12}[0-9]{2})$'),
    email TEXT,
    telefone TEXT,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE rauvotech.categorias (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome TEXT NOT NULL CHECK (btrim(nome) <> ''),
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX categorias_nome_uidx ON rauvotech.categorias (lower(btrim(nome)));

CREATE TABLE rauvotech.produtos (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    categoria_id BIGINT NOT NULL REFERENCES rauvotech.categorias ON DELETE RESTRICT,
    sku TEXT NOT NULL UNIQUE CHECK (sku = upper(btrim(sku)) AND sku <> ''),
    nome TEXT NOT NULL CHECK (btrim(nome) <> ''),
    preco_venda rauvotech.valor_monetario NOT NULL,
    estoque_minimo INTEGER NOT NULL DEFAULT 0 CHECK (estoque_minimo >= 0),
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE rauvotech.servicos (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nome TEXT NOT NULL CHECK (btrim(nome) <> ''),
    descricao TEXT,
    preco rauvotech.valor_monetario NOT NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE rauvotech.compras (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fornecedor_id BIGINT NOT NULL REFERENCES rauvotech.fornecedores ON DELETE RESTRICT,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    situacao TEXT NOT NULL DEFAULT 'pedido'
        CHECK (situacao IN ('pedido', 'recebida_parcialmente', 'recebida', 'cancelada')),
    referencia_documento TEXT,
    criada_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    recebida_em TIMESTAMPTZ CHECK (recebida_em >= criada_em),
    cancelada_em TIMESTAMPTZ CHECK (cancelada_em >= coalesce(recebida_em, criada_em)),
    cancelada_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    motivo_cancelamento TEXT,
    CHECK (situacao <> 'recebida' OR recebida_em IS NOT NULL),
    CHECK (situacao IN ('recebida', 'cancelada') OR recebida_em IS NULL),
    CHECK ((situacao = 'cancelada') = (cancelada_em IS NOT NULL)),
    CONSTRAINT compras_auditoria_cancelamento CHECK (
        (cancelada_por IS NULL AND motivo_cancelamento IS NULL)
        OR (situacao = 'cancelada' AND cancelada_por IS NOT NULL
            AND motivo_cancelamento IS NOT NULL AND motivo_cancelamento ~ '[^[:space:]]')
    ),
    CONSTRAINT compras_cancelamento_auditado CHECK (
        situacao <> 'cancelada' OR (cancelada_por IS NOT NULL AND motivo_cancelamento IS NOT NULL)
    )
);

CREATE TABLE rauvotech.itens_compra (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    compra_id BIGINT NOT NULL REFERENCES rauvotech.compras ON DELETE RESTRICT,
    produto_id BIGINT NOT NULL REFERENCES rauvotech.produtos ON DELETE RESTRICT,
    quantidade INTEGER NOT NULL CHECK (quantidade > 0),
    custo_unitario rauvotech.valor_monetario NOT NULL,
    desconto rauvotech.valor_monetario NOT NULL DEFAULT 0 CHECK (desconto <= quantidade * custo_unitario),
    total NUMERIC(24, 2) GENERATED ALWAYS AS (quantidade * custo_unitario - desconto) STORED,
    UNIQUE (id, produto_id)
);

CREATE TABLE rauvotech.vendas (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cliente_id BIGINT REFERENCES rauvotech.clientes ON DELETE RESTRICT,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    situacao TEXT NOT NULL DEFAULT 'orcamento'
        CHECK (situacao IN ('orcamento', 'pedido', 'faturada', 'cancelada')),
    referencia_faturamento TEXT,
    criada_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    pedido_em TIMESTAMPTZ CHECK (pedido_em >= criada_em),
    faturada_em TIMESTAMPTZ,
    cancelada_em TIMESTAMPTZ CHECK (cancelada_em >= coalesce(faturada_em, pedido_em, criada_em)),
    cancelada_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    motivo_cancelamento TEXT,
    CHECK (situacao NOT IN ('pedido', 'faturada') OR pedido_em IS NOT NULL),
    CHECK (situacao <> 'orcamento' OR pedido_em IS NULL),
    CHECK (situacao <> 'faturada' OR faturada_em IS NOT NULL),
    CHECK (situacao IN ('faturada', 'cancelada') OR faturada_em IS NULL),
    CHECK ((situacao = 'cancelada') = (cancelada_em IS NOT NULL)),
    CONSTRAINT vendas_faturamento_cronologia CHECK (
        faturada_em IS NULL OR (pedido_em IS NOT NULL AND faturada_em >= pedido_em)
    ),
    CONSTRAINT vendas_auditoria_cancelamento CHECK (
        (cancelada_por IS NULL AND motivo_cancelamento IS NULL)
        OR (situacao = 'cancelada' AND cancelada_por IS NOT NULL
            AND motivo_cancelamento IS NOT NULL AND motivo_cancelamento ~ '[^[:space:]]')
    ),
    CONSTRAINT vendas_cancelamento_auditado CHECK (
        situacao <> 'cancelada' OR (cancelada_por IS NOT NULL AND motivo_cancelamento IS NOT NULL)
    )
);

CREATE TABLE rauvotech.itens_venda (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    venda_id BIGINT NOT NULL REFERENCES rauvotech.vendas ON DELETE RESTRICT,
    produto_id BIGINT NOT NULL REFERENCES rauvotech.produtos ON DELETE RESTRICT,
    quantidade INTEGER NOT NULL CHECK (quantidade > 0),
    preco_unitario rauvotech.valor_monetario NOT NULL,
    custo_unitario rauvotech.valor_monetario NOT NULL,
    desconto rauvotech.valor_monetario NOT NULL DEFAULT 0 CHECK (desconto <= quantidade * preco_unitario),
    total NUMERIC(24, 2) GENERATED ALWAYS AS (quantidade * preco_unitario - desconto) STORED,
    UNIQUE (id, produto_id)
);

CREATE TABLE rauvotech.ordens_servico (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cliente_id BIGINT NOT NULL REFERENCES rauvotech.clientes ON DELETE RESTRICT,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    tecnico_id BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    equipamento TEXT NOT NULL CHECK (btrim(equipamento) <> ''),
    numero_serie TEXT,
    problema TEXT NOT NULL CHECK (btrim(problema) <> ''),
    diagnostico TEXT CHECK (btrim(diagnostico) <> ''),
    situacao TEXT NOT NULL DEFAULT 'aberta'
        CHECK (situacao IN ('aberta', 'em_diagnostico', 'aguardando_aprovacao', 'em_execucao',
                            'concluida', 'entregue', 'cancelada')),
    aberta_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    concluida_em TIMESTAMPTZ CHECK (concluida_em >= aberta_em),
    entregue_em TIMESTAMPTZ,
    CONSTRAINT ordens_servico_entrega_cronologia_ck CHECK (entregue_em IS NULL OR (concluida_em IS NOT NULL AND entregue_em >= concluida_em)),
    cancelada_em TIMESTAMPTZ CHECK (cancelada_em >= coalesce(concluida_em, aberta_em)),
    CHECK (situacao NOT IN ('concluida', 'entregue') OR concluida_em IS NOT NULL),
    CHECK (situacao IN ('concluida', 'entregue', 'cancelada') OR concluida_em IS NULL),
    CHECK ((situacao = 'entregue') = (entregue_em IS NOT NULL)),
    revisao BIGINT NOT NULL DEFAULT 0 CHECK (revisao >= 0),
    cancelada_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    motivo_cancelamento TEXT CHECK (btrim(motivo_cancelamento) <> ''),
    CHECK ((situacao = 'cancelada') = (cancelada_em IS NOT NULL)),
    CONSTRAINT ordens_servico_cancelamento_auditoria_ck CHECK ((situacao = 'cancelada' AND cancelada_por IS NOT NULL AND motivo_cancelamento IS NOT NULL)
           OR (situacao <> 'cancelada' AND cancelada_por IS NULL AND motivo_cancelamento IS NULL))
);

CREATE TABLE rauvotech.historico_ordens_servico (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ordem_servico_id BIGINT NOT NULL REFERENCES rauvotech.ordens_servico ON DELETE RESTRICT,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    situacao_anterior TEXT,
    situacao_nova TEXT NOT NULL,
    ocorrida_em TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    observacao TEXT,
    CHECK (CASE
        WHEN situacao_anterior IS NULL THEN situacao_nova = 'aberta'
        WHEN situacao_nova = 'cancelada' THEN situacao_anterior IN
            ('aberta', 'em_diagnostico', 'aguardando_aprovacao', 'em_execucao', 'concluida')
        ELSE coalesce(situacao_nova = CASE situacao_anterior
            WHEN 'aberta' THEN 'em_diagnostico'
            WHEN 'em_diagnostico' THEN 'aguardando_aprovacao'
            WHEN 'aguardando_aprovacao' THEN 'em_execucao'
            WHEN 'em_execucao' THEN 'concluida'
            WHEN 'concluida' THEN 'entregue'
        END, false)
    END)
);
CREATE INDEX historico_os_ordem_data_idx
    ON rauvotech.historico_ordens_servico (ordem_servico_id, ocorrida_em, id);
CREATE UNIQUE INDEX historico_os_situacao_uidx
    ON rauvotech.historico_ordens_servico (ordem_servico_id, situacao_nova);

REVOKE ALL PRIVILEGES ON TABLE rauvotech.historico_ordens_servico FROM PUBLIC;
REVOKE ALL PRIVILEGES ON SEQUENCE rauvotech.historico_ordens_servico_id_seq FROM PUBLIC;

DO $$
DECLARE
    papel name;
BEGIN
    FOR papel IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE rauvotech.historico_ordens_servico FROM %I', papel);
        EXECUTE format('REVOKE ALL PRIVILEGES ON SEQUENCE rauvotech.historico_ordens_servico_id_seq FROM %I', papel);
    END LOOP;
END $$;

CREATE TABLE rauvotech.itens_ordem_servico (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ordem_servico_id BIGINT NOT NULL REFERENCES rauvotech.ordens_servico ON DELETE RESTRICT,
    produto_id BIGINT REFERENCES rauvotech.produtos ON DELETE RESTRICT,
    servico_id BIGINT REFERENCES rauvotech.servicos ON DELETE RESTRICT,
    quantidade INTEGER NOT NULL CHECK (quantidade > 0),
    preco_unitario rauvotech.valor_monetario NOT NULL,
    custo_unitario rauvotech.valor_monetario NOT NULL,
    desconto rauvotech.valor_monetario NOT NULL DEFAULT 0 CHECK (desconto <= quantidade * preco_unitario),
    total NUMERIC(24, 2) GENERATED ALWAYS AS (quantidade * preco_unitario - desconto) STORED,
    CHECK (num_nonnulls(produto_id, servico_id) = 1),
    UNIQUE (id, produto_id)
);

CREATE TABLE rauvotech.movimentacoes_estoque (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    produto_id BIGINT NOT NULL REFERENCES rauvotech.produtos ON DELETE RESTRICT,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    localizacao TEXT NOT NULL CHECK (localizacao = upper(btrim(localizacao)) AND localizacao <> ''),
    tipo TEXT NOT NULL CHECK (tipo IN ('entrada', 'saida', 'ajuste_entrada', 'ajuste_saida')),
    quantidade INTEGER NOT NULL CHECK (quantidade > 0),
    quantidade_contada INTEGER CHECK (quantidade_contada >= 0),
    motivo TEXT CHECK (btrim(motivo) <> ''),
    item_compra_id BIGINT,
    item_venda_id BIGINT,
    item_ordem_servico_id BIGINT,
    estorno_de_id BIGINT UNIQUE,
    tipo_estornavel TEXT GENERATED ALWAYS AS (CASE WHEN estorno_de_id IS NULL THEN tipo END) STORED,
    tipo_original TEXT GENERATED ALWAYS AS (
        CASE tipo
            WHEN 'entrada' THEN 'saida'
            WHEN 'saida' THEN 'entrada'
            WHEN 'ajuste_entrada' THEN 'ajuste_saida'
            WHEN 'ajuste_saida' THEN 'ajuste_entrada'
        END
    ) STORED,
    ocorrida_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    registrada_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (item_compra_id, produto_id) REFERENCES rauvotech.itens_compra (id, produto_id) ON DELETE RESTRICT,
    FOREIGN KEY (item_venda_id, produto_id) REFERENCES rauvotech.itens_venda (id, produto_id) ON DELETE RESTRICT,
    FOREIGN KEY (item_ordem_servico_id, produto_id)
        REFERENCES rauvotech.itens_ordem_servico (id, produto_id) ON DELETE RESTRICT,
    UNIQUE (id, produto_id, localizacao, quantidade, tipo_estornavel),
    FOREIGN KEY (estorno_de_id, produto_id, localizacao, quantidade, tipo_original)
        REFERENCES rauvotech.movimentacoes_estoque (id, produto_id, localizacao, quantidade, tipo_estornavel)
        ON DELETE RESTRICT,
    CHECK (estorno_de_id <> id),
    CHECK (ocorrida_em <= registrada_em),
    CHECK (quantidade_contada IS NULL OR (estorno_de_id IS NULL AND tipo IN ('ajuste_entrada', 'ajuste_saida'))),
    CHECK (
        (estorno_de_id IS NOT NULL AND motivo IS NOT NULL
            AND num_nonnulls(item_compra_id, item_venda_id, item_ordem_servico_id) = 0)
        OR
        (estorno_de_id IS NULL AND (
            (tipo = 'entrada' AND item_compra_id IS NOT NULL AND item_venda_id IS NULL AND item_ordem_servico_id IS NULL)
            OR
            (tipo = 'saida' AND item_compra_id IS NULL AND num_nonnulls(item_venda_id, item_ordem_servico_id) = 1)
            OR
            (tipo IN ('ajuste_entrada', 'ajuste_saida') AND motivo IS NOT NULL
                AND num_nonnulls(item_compra_id, item_venda_id, item_ordem_servico_id) = 0)
        ))
    )
);

CREATE TABLE rauvotech.lancamentos_financeiros (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    tipo TEXT NOT NULL CHECK (tipo IN ('a_pagar', 'a_receber')),
    descricao TEXT NOT NULL CHECK (btrim(descricao) <> ''),
    valor rauvotech.valor_monetario NOT NULL CHECK (valor > 0),
    compra_id BIGINT REFERENCES rauvotech.compras ON DELETE RESTRICT,
    venda_id BIGINT REFERENCES rauvotech.vendas ON DELETE RESTRICT,
    ordem_servico_id BIGINT REFERENCES rauvotech.ordens_servico ON DELETE RESTRICT,
    cliente_id BIGINT REFERENCES rauvotech.clientes ON DELETE RESTRICT,
    fornecedor_id BIGINT REFERENCES rauvotech.fornecedores ON DELETE RESTRICT,
    competencia_em TIMESTAMPTZ NOT NULL,
    vencimento_em TIMESTAMPTZ NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cancelado_em TIMESTAMPTZ CHECK (cancelado_em >= criado_em),
    cancelado_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    motivo_cancelamento TEXT CHECK (btrim(motivo_cancelamento) <> ''),
    CHECK (num_nonnulls(compra_id, venda_id, ordem_servico_id, cliente_id, fornecedor_id) <= 1),
    CHECK (tipo = 'a_pagar' OR num_nonnulls(compra_id, fornecedor_id) = 0),
    CHECK (tipo = 'a_receber' OR num_nonnulls(venda_id, ordem_servico_id, cliente_id) = 0),
    CHECK (num_nonnulls(cancelado_em, cancelado_por, motivo_cancelamento) IN (0, 3))
);

CREATE TABLE rauvotech.movimentacoes_financeiras (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lancamento_id BIGINT NOT NULL REFERENCES rauvotech.lancamentos_financeiros ON DELETE RESTRICT,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    natureza TEXT NOT NULL CHECK (natureza IN ('liquidacao', 'estorno')),
    valor rauvotech.valor_monetario NOT NULL CHECK (valor > 0),
    meio TEXT NOT NULL CHECK (btrim(meio) <> ''),
    motivo TEXT CHECK (btrim(motivo) <> ''),
    estorno_de_id BIGINT UNIQUE,
    estornavel BOOLEAN GENERATED ALWAYS AS (natureza = 'liquidacao') STORED,
    original_estornavel BOOLEAN GENERATED ALWAYS AS (TRUE) STORED,
    ocorrida_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    registrada_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (id, lancamento_id, valor, estornavel),
    FOREIGN KEY (estorno_de_id, lancamento_id, valor, original_estornavel)
        REFERENCES rauvotech.movimentacoes_financeiras (id, lancamento_id, valor, estornavel) ON DELETE RESTRICT,
    CHECK (estorno_de_id <> id),
    CHECK (ocorrida_em <= registrada_em),
    CHECK ((natureza = 'estorno') = (estorno_de_id IS NOT NULL)),
    CHECK (natureza <> 'estorno' OR motivo IS NOT NULL)
);

CREATE INDEX produtos_categoria_idx ON rauvotech.produtos (categoria_id);
CREATE INDEX compras_fornecedor_idx ON rauvotech.compras (fornecedor_id);
CREATE INDEX compras_usuario_idx ON rauvotech.compras (usuario_id);
CREATE INDEX compras_situacao_data_idx ON rauvotech.compras (situacao, criada_em);
CREATE INDEX itens_compra_compra_idx ON rauvotech.itens_compra (compra_id);
CREATE INDEX itens_compra_produto_idx ON rauvotech.itens_compra (produto_id);
CREATE INDEX vendas_cliente_idx ON rauvotech.vendas (cliente_id);
CREATE INDEX vendas_usuario_idx ON rauvotech.vendas (usuario_id);
CREATE INDEX vendas_situacao_data_idx ON rauvotech.vendas (situacao, criada_em);
CREATE INDEX vendas_faturamento_idx ON rauvotech.vendas (faturada_em) WHERE faturada_em IS NOT NULL;
CREATE INDEX itens_venda_venda_idx ON rauvotech.itens_venda (venda_id);
CREATE INDEX itens_venda_produto_idx ON rauvotech.itens_venda (produto_id);
CREATE INDEX ordens_servico_cliente_idx ON rauvotech.ordens_servico (cliente_id);
CREATE INDEX ordens_servico_usuario_idx ON rauvotech.ordens_servico (usuario_id);
CREATE INDEX ordens_servico_tecnico_idx ON rauvotech.ordens_servico (tecnico_id);
CREATE INDEX ordens_servico_situacao_data_idx ON rauvotech.ordens_servico (situacao, aberta_em);
CREATE INDEX itens_os_ordem_idx ON rauvotech.itens_ordem_servico (ordem_servico_id);
CREATE INDEX itens_os_produto_idx ON rauvotech.itens_ordem_servico (produto_id);
CREATE INDEX itens_os_servico_idx ON rauvotech.itens_ordem_servico (servico_id);
CREATE INDEX estoque_produto_local_data_idx ON rauvotech.movimentacoes_estoque (produto_id, localizacao, ocorrida_em);
CREATE INDEX estoque_usuario_idx ON rauvotech.movimentacoes_estoque (usuario_id);
CREATE INDEX estoque_item_compra_idx ON rauvotech.movimentacoes_estoque (item_compra_id);
CREATE INDEX estoque_item_venda_idx ON rauvotech.movimentacoes_estoque (item_venda_id);
CREATE INDEX estoque_item_os_idx ON rauvotech.movimentacoes_estoque (item_ordem_servico_id);
CREATE INDEX lancamentos_usuario_idx ON rauvotech.lancamentos_financeiros (usuario_id);
CREATE INDEX lancamentos_cancelado_por_idx ON rauvotech.lancamentos_financeiros (cancelado_por);
CREATE INDEX lancamentos_compra_idx ON rauvotech.lancamentos_financeiros (compra_id);
CREATE INDEX lancamentos_venda_idx ON rauvotech.lancamentos_financeiros (venda_id);
CREATE INDEX lancamentos_os_idx ON rauvotech.lancamentos_financeiros (ordem_servico_id);
CREATE INDEX lancamentos_cliente_idx ON rauvotech.lancamentos_financeiros (cliente_id);
CREATE INDEX lancamentos_fornecedor_idx ON rauvotech.lancamentos_financeiros (fornecedor_id);
CREATE INDEX lancamentos_competencia_idx ON rauvotech.lancamentos_financeiros (competencia_em);
CREATE INDEX lancamentos_vencimento_idx ON rauvotech.lancamentos_financeiros (tipo, vencimento_em)
    WHERE cancelado_em IS NULL;
CREATE INDEX financeiro_lancamento_data_idx ON rauvotech.movimentacoes_financeiras (lancamento_id, ocorrida_em);
CREATE INDEX financeiro_fluxo_idx ON rauvotech.movimentacoes_financeiras (ocorrida_em);
CREATE INDEX financeiro_usuario_idx ON rauvotech.movimentacoes_financeiras (usuario_id);

REVOKE ALL ON ALL TABLES IN SCHEMA rauvotech FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA rauvotech FROM PUBLIC;
REVOKE ALL ON DOMAIN rauvotech.valor_monetario FROM PUBLIC;

DO $$
DECLARE
    papel TEXT;
BEGIN
    FOR papel IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
        EXECUTE format('REVOKE ALL ON SCHEMA rauvotech FROM %I', papel);
        EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA rauvotech FROM %I', papel);
        EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA rauvotech FROM %I', papel);
        EXECUTE format('REVOKE ALL ON DOMAIN rauvotech.valor_monetario FROM %I', papel);
    END LOOP;
END
$$;

COMMIT;
