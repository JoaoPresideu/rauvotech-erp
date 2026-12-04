-- Privilégios efetivos, inclusive concessões feitas a PUBLIC e papéis associados.
SELECT r.rolname AS papel,
       pg_has_role('rauvotech_app'::name, r.oid, 'USAGE') AS privilegios_disponiveis_sem_set_role,
       t.relname AS tabela,
       pg_get_userbyid(t.relowner) AS proprietario,
       r.oid = t.relowner AS e_proprietario,
       r.rolsuper AS e_superusuario,
       has_table_privilege(r.oid, t.oid, 'SELECT') AS pode_ler,
       has_table_privilege(r.oid, t.oid, 'INSERT') AS pode_inserir,
       has_table_privilege(r.oid, t.oid, 'UPDATE') AS pode_atualizar_tabela,
       has_table_privilege(r.oid, t.oid, 'DELETE') AS pode_excluir,
       has_table_privilege(r.oid, t.oid, 'TRUNCATE') AS pode_truncar,
       ARRAY(SELECT c.attname FROM pg_attribute c
             WHERE c.attrelid = t.oid AND c.attnum > 0 AND NOT c.attisdropped
               AND has_column_privilege(r.oid, t.oid, c.attnum, 'SELECT')
             ORDER BY c.attnum) AS colunas_legiveis,
       ARRAY(SELECT c.attname FROM pg_attribute c
             WHERE c.attrelid = t.oid AND c.attnum > 0 AND NOT c.attisdropped
               AND has_column_privilege(r.oid, t.oid, c.attnum, 'INSERT')
             ORDER BY c.attnum) AS colunas_inseriveis,
       ARRAY(SELECT c.attname FROM pg_attribute c
             WHERE c.attrelid = t.oid AND c.attnum > 0 AND NOT c.attisdropped
               AND has_column_privilege(r.oid, t.oid, c.attnum, 'UPDATE')
             ORDER BY c.attnum) AS colunas_atualizaveis
FROM pg_roles r
CROSS JOIN pg_class t
WHERE t.oid IN ('rauvotech.ordens_servico'::regclass, 'rauvotech.itens_ordem_servico'::regclass,
                'rauvotech.historico_ordens_servico'::regclass)
  AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
ORDER BY r.rolname, t.relname;

SELECT tabela,
       has_table_privilege('rauvotech_app', tabela, 'SELECT')
       AND has_any_column_privilege('rauvotech_app', tabela, 'UPDATE') AS pode_bloquear
FROM (VALUES ('rauvotech.ordens_servico'), ('rauvotech.usuarios'), ('rauvotech.clientes'),
             ('rauvotech.produtos'), ('rauvotech.servicos'), ('rauvotech.lancamentos_financeiros')) AS bloqueios(tabela)
ORDER BY tabela;

SELECT r.rolname AS papel,
       has_sequence_privilege(r.oid, 'rauvotech.historico_ordens_servico_id_seq', 'USAGE') AS pode_usar_sequencia
FROM pg_roles r
WHERE r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER')
ORDER BY r.rolname;

SELECT tabela,
       has_table_privilege('rauvotech_app', tabela, 'SELECT') AS pode_ler,
       has_table_privilege('rauvotech_app', tabela, 'INSERT') AS pode_inserir,
       ARRAY(SELECT c.attname FROM pg_attribute c
             WHERE c.attrelid = tabela::regclass AND c.attnum > 0 AND NOT c.attisdropped
               AND has_column_privilege('rauvotech_app', tabela, c.attname::text, 'UPDATE')
             ORDER BY c.attnum) AS colunas_atualizaveis
FROM (VALUES ('rauvotech.movimentacoes_estoque'), ('rauvotech.lancamentos_financeiros'),
             ('rauvotech.movimentacoes_financeiras')) AS integracoes(tabela)
ORDER BY tabela;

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

    IF NOT (
        has_table_privilege('rauvotech_app', 'rauvotech.movimentacoes_estoque', 'SELECT')
        AND has_table_privilege('rauvotech_app', 'rauvotech.movimentacoes_estoque', 'INSERT')
        AND has_table_privilege('rauvotech_app', 'rauvotech.lancamentos_financeiros', 'INSERT')
        AND has_column_privilege('rauvotech_app', 'rauvotech.lancamentos_financeiros', 'cancelado_em', 'UPDATE')
        AND has_column_privilege('rauvotech_app', 'rauvotech.lancamentos_financeiros', 'cancelado_por', 'UPDATE')
        AND has_column_privilege('rauvotech_app', 'rauvotech.lancamentos_financeiros', 'motivo_cancelamento', 'UPDATE')
        AND has_table_privilege('rauvotech_app', 'rauvotech.movimentacoes_financeiras', 'SELECT')
    ) THEN
        RAISE EXCEPTION 'Faltam privilégios de integração com Estoque ou Financeiro.';
    END IF;
END $$;
