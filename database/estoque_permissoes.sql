BEGIN;

GRANT SELECT, INSERT ON TABLE rauvotech.movimentacoes_estoque TO rauvotech_app;
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE rauvotech.movimentacoes_estoque FROM rauvotech_app;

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
