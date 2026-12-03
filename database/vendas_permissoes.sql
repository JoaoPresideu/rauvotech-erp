-- Instalações existentes. Execute após a migração de auditoria.
BEGIN;

-- Revoga também concessões diretas por coluna, que sobrevivem à revogação na tabela.
DO $$
DECLARE
    tabela regclass;
    colunas text;
BEGIN
    FOREACH tabela IN ARRAY ARRAY[
        'rauvotech.itens_venda'::regclass,
        'rauvotech.vendas'::regclass
    ] LOOP
        SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO colunas
        FROM pg_attribute WHERE attrelid = tabela AND attnum > 0 AND NOT attisdropped;
        EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON TABLE %s FROM rauvotech_app', tabela);
        EXECUTE format('REVOKE UPDATE (%s) ON TABLE %s FROM rauvotech_app', colunas, tabela);
        EXECUTE format('GRANT SELECT, INSERT ON TABLE %s TO rauvotech_app', tabela);
    END LOOP;
END $$;

GRANT UPDATE (situacao, pedido_em, faturada_em, referencia_faturamento, cancelada_em, cancelada_por, motivo_cancelamento)
    ON TABLE rauvotech.vendas TO rauvotech_app;

-- Aborta se PUBLIC, propriedade ou um papel associado mantiver escrita proibida.
DO $$
DECLARE
    violacao record;
BEGIN
    WITH alvos(tabela, colunas_editaveis) AS (
        VALUES ('rauvotech.itens_venda'::regclass, ARRAY[]::text[]),
               ('rauvotech.vendas'::regclass,
                ARRAY['situacao', 'pedido_em', 'faturada_em', 'referencia_faturamento', 'cancelada_em',
                      'cancelada_por', 'motivo_cancelamento'])
    )
    SELECT r.rolname AS papel, a.tabela INTO violacao
    FROM alvos a JOIN pg_class t ON t.oid = a.tabela
    CROSS JOIN pg_roles r
    WHERE (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
      AND (r.rolsuper OR r.oid = t.relowner
           OR has_table_privilege(r.oid, t.oid, 'UPDATE, DELETE, TRUNCATE')
           OR EXISTS (
               SELECT 1 FROM pg_attribute c
               WHERE c.attrelid = t.oid AND c.attnum > 0 AND NOT c.attisdropped
                 AND NOT (c.attname::text = ANY (a.colunas_editaveis))
                 AND has_column_privilege(r.oid, t.oid, c.attnum, 'UPDATE')
           ))
    LIMIT 1;

    IF FOUND THEN
        RAISE EXCEPTION 'Papel % mantém acesso de modificação proibido em %.', violacao.papel, violacao.tabela;
    END IF;

    IF NOT (
        has_table_privilege('rauvotech_app', 'rauvotech.clientes', 'SELECT')
        AND has_any_column_privilege('rauvotech_app', 'rauvotech.clientes', 'UPDATE')
        AND has_table_privilege('rauvotech_app', 'rauvotech.produtos', 'SELECT')
        AND has_any_column_privilege('rauvotech_app', 'rauvotech.produtos', 'UPDATE')
        AND has_table_privilege('rauvotech_app', 'rauvotech.lancamentos_financeiros', 'SELECT')
        AND has_any_column_privilege('rauvotech_app', 'rauvotech.lancamentos_financeiros', 'UPDATE')
        AND has_table_privilege('rauvotech_app', 'rauvotech.movimentacoes_estoque', 'SELECT')
        AND has_table_privilege('rauvotech_app', 'rauvotech.movimentacoes_estoque', 'INSERT')
    ) THEN
        RAISE EXCEPTION 'Faltam privilégios para os bloqueios de cadastros ou para a integração de Estoque e Financeiro.';
    END IF;
END $$;

COMMIT;
