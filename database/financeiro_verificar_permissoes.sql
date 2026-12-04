-- Diagnóstico de privilégios efetivos e dos papéis alcançáveis por associação.
SELECT r.rolname AS papel, r.rolsuper AS superusuario,
       pg_has_role('rauvotech_app'::name, r.oid, 'USAGE') AS disponivel_sem_set_role,
       t.oid::regclass AS tabela, pg_get_userbyid(t.relowner) AS proprietario,
       r.oid = t.relowner AS e_proprietario,
       has_table_privilege(r.oid, t.oid, 'SELECT') AS leitura,
       has_table_privilege(r.oid, t.oid, 'INSERT') AS insercao,
       has_table_privilege(r.oid, t.oid, 'DELETE') AS exclusao,
       has_table_privilege(r.oid, t.oid, 'TRUNCATE') AS truncamento,
       has_table_privilege(r.oid, t.oid, 'UPDATE') AS atualizacao_tabela,
       ARRAY(SELECT p.privilegio
             FROM unnest(ARRAY['UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER']) p(privilegio)
             WHERE has_table_privilege(r.oid, t.oid, p.privilegio)) AS privilegios_proibidos_tabela,
       ARRAY(SELECT a.attname FROM pg_attribute a
             WHERE a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
               AND (t.oid = 'rauvotech.movimentacoes_financeiras'::regclass
                    OR a.attname::text NOT IN ('cancelado_em', 'cancelado_por', 'motivo_cancelamento'))
               AND has_column_privilege(r.oid, t.oid, a.attnum, 'UPDATE')
             ORDER BY a.attnum) AS atualizacoes_proibidas_por_coluna,
       ARRAY(SELECT a.attname FROM pg_attribute a
             WHERE a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
               AND has_column_privilege(r.oid, t.oid, a.attnum, 'UPDATE')
             ORDER BY a.attnum) AS colunas_atualizaveis,
       ARRAY(SELECT a.attname FROM pg_attribute a
             WHERE a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
               AND has_column_privilege(r.oid, t.oid, a.attnum, 'SELECT')
             ORDER BY a.attnum) AS colunas_legiveis,
       ARRAY(SELECT a.attname FROM pg_attribute a
             WHERE a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
               AND has_column_privilege(r.oid, t.oid, a.attnum, 'INSERT')
             ORDER BY a.attnum) AS colunas_inseriveis
FROM pg_roles r CROSS JOIN pg_class t
WHERE t.oid IN ('rauvotech.lancamentos_financeiros'::regclass, 'rauvotech.movimentacoes_financeiras'::regclass)
  AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
ORDER BY papel, tabela;

-- ACLs de PUBLIC em tabelas, colunas e sequências.
WITH objetos AS (
    SELECT t.oid::regclass AS objeto, t.relacl, NULL::name AS coluna FROM pg_class t
    WHERE t.oid IN ('rauvotech.lancamentos_financeiros'::regclass, 'rauvotech.movimentacoes_financeiras'::regclass,
                    'rauvotech.lancamentos_financeiros_id_seq'::regclass, 'rauvotech.movimentacoes_financeiras_id_seq'::regclass)
    UNION ALL
    SELECT a.attrelid::regclass, a.attacl, a.attname FROM pg_attribute a
    WHERE a.attrelid IN ('rauvotech.lancamentos_financeiros'::regclass, 'rauvotech.movimentacoes_financeiras'::regclass)
      AND a.attnum > 0 AND NOT a.attisdropped
)
SELECT objeto, coluna, acl.privilege_type AS privilegio_publico
FROM objetos CROSS JOIN LATERAL aclexplode(relacl) acl WHERE acl.grantee = 0
ORDER BY objeto, coluna, privilegio_publico;

SELECT alvo, has_table_privilege('rauvotech_app', alvo, 'SELECT')
       AND has_any_column_privilege('rauvotech_app', alvo, 'UPDATE') AS pode_bloquear
FROM unnest(ARRAY['rauvotech.lancamentos_financeiros', 'rauvotech.clientes', 'rauvotech.fornecedores']) alvo;

SELECT alvo, has_table_privilege('rauvotech_app', alvo, 'SELECT') AS leitura
FROM unnest(ARRAY['rauvotech.compras', 'rauvotech.vendas', 'rauvotech.ordens_servico',
                  'rauvotech.clientes', 'rauvotech.fornecedores', 'rauvotech.usuarios']) alvo;

SELECT r.rolname AS papel, s.oid::regclass AS sequencia, pg_get_userbyid(s.relowner) AS proprietario,
       has_sequence_privilege(r.oid, s.oid, 'USAGE') AS uso,
       has_sequence_privilege(r.oid, s.oid, 'SELECT') AS leitura,
       has_sequence_privilege(r.oid, s.oid, 'UPDATE') AS atualizacao
FROM pg_roles r CROSS JOIN pg_class s
WHERE s.oid IN ('rauvotech.lancamentos_financeiros_id_seq'::regclass, 'rauvotech.movimentacoes_financeiras_id_seq'::regclass)
  AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
ORDER BY papel, sequencia;

DO $$
DECLARE
    titulos regclass := 'rauvotech.lancamentos_financeiros';
    movimentos regclass := 'rauvotech.movimentacoes_financeiras';
    sequencias regclass[] := ARRAY['rauvotech.lancamentos_financeiros_id_seq'::regclass,
                                  'rauvotech.movimentacoes_financeiras_id_seq'::regclass];
    auditoria text[] := ARRAY['cancelado_em', 'cancelado_por', 'motivo_cancelamento'];
    violacao record;
BEGIN
    WITH objetos AS (
        SELECT t.oid::regclass AS objeto, t.relacl AS acl, NULL::name AS coluna FROM pg_class t
        WHERE t.oid IN (titulos, movimentos) OR t.oid = ANY(sequencias)
        UNION ALL
        SELECT a.attrelid::regclass, a.attacl, a.attname FROM pg_attribute a
        WHERE a.attrelid IN (titulos, movimentos) AND a.attnum > 0 AND NOT a.attisdropped
    )
    SELECT o.objeto, o.coluna, acl.privilege_type AS privilegio INTO violacao
    FROM objetos o CROSS JOIN LATERAL aclexplode(o.acl) acl
    WHERE acl.grantee = 0
    LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'PUBLIC tem privilégio % em % (%).',
            violacao.privilegio, violacao.objeto, COALESCE(violacao.coluna::text, 'objeto');
    END IF;

    SELECT r.rolname AS papel, t.oid::regclass AS tabela INTO violacao
    FROM pg_roles r CROSS JOIN pg_class t
    WHERE t.oid IN (titulos, movimentos)
      AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
      AND (r.rolsuper OR r.oid = t.relowner
           OR has_table_privilege(r.oid, t.oid, 'UPDATE, DELETE, TRUNCATE, TRIGGER')
           OR EXISTS (
               SELECT 1 FROM pg_attribute a
               WHERE a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
                 AND (t.oid = movimentos OR NOT a.attname::text = ANY(auditoria))
                 AND has_column_privilege(r.oid, t.oid, a.attnum, 'UPDATE')
           ))
    LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'Papel % mantém privilégio proibido em %.', violacao.papel, violacao.tabela;
    END IF;

    IF EXISTS (
        SELECT 1 FROM unnest(ARRAY['rauvotech.compras', 'rauvotech.vendas', 'rauvotech.ordens_servico',
                                 'rauvotech.clientes', 'rauvotech.fornecedores', 'rauvotech.usuarios']) alvo
        WHERE NOT has_table_privilege('rauvotech_app', alvo, 'SELECT')
    ) THEN
        RAISE EXCEPTION 'Falta leitura de documentos comerciais ou cadastros usados pelo Financeiro.';
    END IF;

    IF EXISTS (
        SELECT 1 FROM unnest(ARRAY[titulos, movimentos]) alvo
        WHERE NOT has_table_privilege('rauvotech_app', alvo, 'SELECT')
           OR NOT has_table_privilege('rauvotech_app', alvo, 'INSERT')
    ) OR EXISTS (
        SELECT 1 FROM unnest(auditoria) coluna
        WHERE NOT has_column_privilege('rauvotech_app', titulos, coluna, 'UPDATE')
    ) OR EXISTS (
        SELECT 1 FROM unnest(ARRAY['rauvotech.clientes', 'rauvotech.fornecedores']) alvo
        WHERE NOT has_table_privilege('rauvotech_app', alvo, 'SELECT')
           OR NOT has_any_column_privilege('rauvotech_app', alvo, 'UPDATE')
    ) OR EXISTS (
        SELECT 1 FROM unnest(ARRAY[titulos, movimentos]) alvo
        WHERE NOT has_sequence_privilege('rauvotech_app', pg_get_serial_sequence(alvo::text, 'id'), 'USAGE')
           OR NOT has_sequence_privilege('rauvotech_app', pg_get_serial_sequence(alvo::text, 'id'), 'SELECT')
    ) OR NOT has_schema_privilege('rauvotech_app', 'rauvotech', 'USAGE') THEN
        RAISE EXCEPTION 'Faltam privilégios para consultas, gravações, bloqueios ou sequências do Financeiro.';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles r CROSS JOIN pg_class s
        WHERE s.oid = ANY(sequencias)
          AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
          AND (r.oid = s.relowner OR has_sequence_privilege(r.oid, s.oid, 'UPDATE'))
    ) THEN
        RAISE EXCEPTION 'Um papel da aplicação pode redefinir uma sequência financeira.';
    END IF;
END $$;
