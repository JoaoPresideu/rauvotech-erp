BEGIN;

REVOKE ALL PRIVILEGES ON DATABASE postgres FROM rauvotech_app;
REVOKE ALL PRIVILEGES ON SCHEMA rauvotech FROM rauvotech_app;
REVOKE ALL PRIVILEGES ON DOMAIN rauvotech.valor_monetario FROM rauvotech_app;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA rauvotech FROM rauvotech_app;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA rauvotech FROM rauvotech_app;

GRANT CONNECT ON DATABASE postgres TO rauvotech_app;
GRANT USAGE ON SCHEMA rauvotech TO rauvotech_app;
GRANT USAGE ON DOMAIN rauvotech.valor_monetario TO rauvotech_app;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA rauvotech TO rauvotech_app;
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE rauvotech.movimentacoes_estoque FROM rauvotech_app;
GRANT DELETE ON TABLE
    rauvotech.clientes,
    rauvotech.fornecedores,
    rauvotech.categorias,
    rauvotech.produtos,
    rauvotech.servicos
TO rauvotech_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA rauvotech TO rauvotech_app;

-- A tabela é somente de acréscimo para o papel da aplicação.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_roles r
        WHERE (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
          AND (has_any_column_privilege(r.oid, 'rauvotech.movimentacoes_estoque', 'UPDATE')
               OR has_table_privilege(r.oid, 'rauvotech.movimentacoes_estoque', 'DELETE, TRUNCATE')
               OR r.oid = (SELECT relowner FROM pg_class
                           WHERE oid = 'rauvotech.movimentacoes_estoque'::regclass))
    ) THEN
        RAISE EXCEPTION 'Um papel acessível a rauvotech_app mantém acesso de modificação ao histórico de estoque.';
    END IF;
END $$;

COMMIT;
