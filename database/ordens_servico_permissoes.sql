BEGIN;

DO $$
DECLARE
    tabela regclass;
    colunas text;
BEGIN
    FOREACH tabela IN ARRAY ARRAY[
        'rauvotech.ordens_servico'::regclass,
        'rauvotech.itens_ordem_servico'::regclass,
        'rauvotech.historico_ordens_servico'::regclass
    ] LOOP
        SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO colunas
        FROM pg_attribute WHERE attrelid = tabela AND attnum > 0 AND NOT attisdropped;
        EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON TABLE %s FROM rauvotech_app', tabela);
        EXECUTE format('REVOKE UPDATE (%s) ON TABLE %s FROM rauvotech_app', colunas, tabela);
        EXECUTE format('GRANT SELECT, INSERT ON TABLE %s TO rauvotech_app', tabela);
    END LOOP;
END $$;

GRANT UPDATE (tecnico_id, diagnostico, situacao, revisao, concluida_em, entregue_em, cancelada_em, cancelada_por, motivo_cancelamento)
    ON TABLE rauvotech.ordens_servico TO rauvotech_app;
GRANT USAGE ON SEQUENCE rauvotech.historico_ordens_servico_id_seq TO rauvotech_app;

DO $$
DECLARE
    violacao record;
BEGIN
    WITH alvos(tabela, colunas_editaveis) AS (
        VALUES ('rauvotech.ordens_servico'::regclass, ARRAY['tecnico_id', 'diagnostico', 'situacao', 'revisao', 'concluida_em', 'entregue_em', 'cancelada_em', 'cancelada_por', 'motivo_cancelamento']),
               ('rauvotech.itens_ordem_servico'::regclass, ARRAY[]::text[]),
               ('rauvotech.historico_ordens_servico'::regclass, ARRAY[]::text[])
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

    IF EXISTS (
        SELECT 1 FROM unnest(ARRAY['rauvotech.ordens_servico', 'rauvotech.itens_ordem_servico', 'rauvotech.historico_ordens_servico']) alvo
        WHERE NOT has_table_privilege('rauvotech_app', alvo, 'SELECT')
           OR NOT has_table_privilege('rauvotech_app', alvo, 'INSERT')
    ) OR EXISTS (
        SELECT 1 FROM unnest(ARRAY['tecnico_id', 'diagnostico', 'situacao', 'revisao', 'concluida_em', 'entregue_em', 'cancelada_em', 'cancelada_por', 'motivo_cancelamento']) coluna
        WHERE NOT has_column_privilege('rauvotech_app', 'rauvotech.ordens_servico', coluna, 'UPDATE')
    ) OR EXISTS (
        SELECT 1 FROM unnest(ARRAY['usuarios', 'clientes', 'produtos', 'servicos', 'lancamentos_financeiros']) alvo
        WHERE NOT has_table_privilege('rauvotech_app', 'rauvotech.' || alvo, 'SELECT')
           OR NOT has_any_column_privilege('rauvotech_app', 'rauvotech.' || alvo, 'UPDATE')
    ) OR NOT has_sequence_privilege(
        'rauvotech_app', 'rauvotech.historico_ordens_servico_id_seq', 'USAGE'
    ) THEN
        RAISE EXCEPTION 'Faltam privilégios de Ordens de Serviço ou de bloqueio dos cadastros.';
    END IF;
END $$;

COMMIT;
