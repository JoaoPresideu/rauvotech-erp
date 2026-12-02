-- Esperado para rauvotech_app: leitura e inserção verdadeiras, demais colunas falsas.
-- Nos papéis associados, permissões de leitura e inserção podem variar.
SELECT r.rolname AS papel,
       has_table_privilege(r.oid, t.oid, 'SELECT') AS pode_ler,
       has_table_privilege(r.oid, t.oid, 'INSERT') AS pode_inserir,
       has_table_privilege(r.oid, t.oid, 'UPDATE') AS pode_atualizar_tabela,
       has_any_column_privilege(r.oid, t.oid, 'UPDATE') AS pode_atualizar_alguma_coluna,
       has_table_privilege(r.oid, t.oid, 'DELETE') AS pode_excluir,
       has_table_privilege(r.oid, t.oid, 'TRUNCATE') AS pode_truncar,
       r.oid = t.relowner AS proprietario
FROM pg_roles r
CROSS JOIN pg_class t
WHERE t.oid = 'rauvotech.movimentacoes_estoque'::regclass
  AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
ORDER BY r.rolname;

-- Esperado: verdadeiro. O bloqueio de estoque é feito na linha do produto.
SELECT has_any_column_privilege('rauvotech_app', 'rauvotech.produtos', 'UPDATE')
       AS privilegio_para_bloquear_produtos;
