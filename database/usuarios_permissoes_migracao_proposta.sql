-- Revisão manual para instalações existentes. Afeta apenas usuarios e sua sequência.
BEGIN;

-- O bloqueio FOR SHARE da OS exige UPDATE em pelo menos uma coluna.
-- atualizado_em não controla autenticação nem autorização.
REVOKE ALL PRIVILEGES ON TABLE rauvotech.usuarios FROM rauvotech_app, PUBLIC;
REVOKE ALL PRIVILEGES (id, nome, email, google_sub, perfil, ativo, criado_em, atualizado_em)
    ON TABLE rauvotech.usuarios FROM rauvotech_app, PUBLIC;
REVOKE ALL PRIVILEGES ON SEQUENCE rauvotech.usuarios_id_seq FROM rauvotech_app, PUBLIC;
GRANT SELECT ON TABLE rauvotech.usuarios TO rauvotech_app;
GRANT UPDATE (atualizado_em) ON TABLE rauvotech.usuarios TO rauvotech_app;

-- Verifica o acesso efetivo, inclusive por papéis associados e concessões públicas.
DO $$
DECLARE
    usuarios regclass := 'rauvotech.usuarios';
    sequencia regclass := 'rauvotech.usuarios_id_seq';
    papel_incompativel name;
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_class t CROSS JOIN LATERAL aclexplode(t.relacl) a
        WHERE t.oid IN (usuarios, sequencia) AND a.grantee = 0
        UNION ALL
        SELECT 1 FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
        WHERE c.attrelid = usuarios AND c.attnum > 0 AND NOT c.attisdropped AND a.grantee = 0
    ) THEN
        RAISE EXCEPTION 'PUBLIC tem privilégios em usuarios ou em sua sequência.';
    END IF;

    SELECT r.rolname INTO papel_incompativel
    FROM pg_roles r
    WHERE (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
      AND (r.rolsuper OR r.rolcreaterole
           OR EXISTS (SELECT 1 FROM pg_class t WHERE t.oid IN (usuarios, sequencia) AND t.relowner = r.oid)
           OR has_table_privilege(r.oid, usuarios, 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
           OR has_any_column_privilege(r.oid, usuarios, 'INSERT, REFERENCES')
           OR EXISTS (
               SELECT 1 FROM pg_attribute c
               WHERE c.attrelid = usuarios AND c.attnum > 0 AND NOT c.attisdropped
                 AND c.attname <> 'atualizado_em'
                 AND has_column_privilege(r.oid, usuarios, c.attnum, 'UPDATE')
           )
           OR has_sequence_privilege(r.oid, sequencia, 'USAGE, SELECT, UPDATE'))
    ORDER BY r.rolname
    LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'Papel % mantém privilégios proibidos em usuarios ou em sua sequência.', papel_incompativel;
    END IF;

    IF NOT (has_table_privilege('rauvotech_app', usuarios, 'SELECT')
            AND has_column_privilege('rauvotech_app', usuarios, 'atualizado_em', 'UPDATE')) THEN
        RAISE EXCEPTION 'Faltam privilégios para a consulta de usuarios ou para o bloqueio de técnicos.';
    END IF;
END $$;

COMMIT;
