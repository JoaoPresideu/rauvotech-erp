-- Para rauvotech_app, SELECT e INSERT devem ser verdadeiros nas cinco tabelas.
-- A lista de UPDATE deve conter somente as colunas de auditoria e situação permitidas.
-- Em todos os papéis, UPDATE de tabela, DELETE, TRUNCATE e é_proprietario devem ser falsos.
SELECT r.rolname AS papel,
       pg_has_role('rauvotech_app'::name, r.oid, 'USAGE') AS privilegios_disponiveis_sem_set_role,
       t.relname AS tabela,
       pg_get_userbyid(t.relowner) AS proprietario,
       r.oid = t.relowner AS e_proprietario,
       r.rolsuper AS e_superusuario,
       has_table_privilege(r.oid, t.oid, 'SELECT') AS pode_ler,
       has_table_privilege(r.oid, t.oid, 'INSERT') AS pode_inserir,
       has_table_privilege(r.oid, t.oid, 'UPDATE') AS pode_atualizar_tabela,
       ARRAY(
           SELECT c.attname::text
           FROM pg_attribute c
           WHERE c.attrelid = t.oid AND c.attnum > 0 AND NOT c.attisdropped
             AND has_column_privilege(r.oid, t.oid, c.attnum, 'UPDATE')
           ORDER BY c.attnum
       ) AS colunas_atualizaveis,
       has_table_privilege(r.oid, t.oid, 'DELETE') AS pode_excluir,
       has_table_privilege(r.oid, t.oid, 'TRUNCATE') AS pode_truncar
FROM pg_roles r
CROSS JOIN pg_class t
WHERE t.oid IN ('rauvotech.compras'::regclass, 'rauvotech.itens_compra'::regclass,
                'rauvotech.lancamentos_financeiros'::regclass, 'rauvotech.movimentacoes_financeiras'::regclass,
                'rauvotech.movimentacoes_estoque'::regclass)
  AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
ORDER BY r.rolname, t.relname;

-- Esperado: verdadeiro para os quatro pré-requisitos de bloqueio.
SELECT tabela,
       has_table_privilege('rauvotech_app', tabela, 'SELECT')
       AND has_any_column_privilege('rauvotech_app', tabela, 'UPDATE') AS pode_bloquear
FROM (VALUES ('rauvotech.fornecedores'), ('rauvotech.produtos'), ('rauvotech.compras'),
             ('rauvotech.lancamentos_financeiros')) AS bloqueios(tabela)
ORDER BY tabela;
