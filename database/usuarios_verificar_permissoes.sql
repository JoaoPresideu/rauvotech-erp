-- Privilégios efetivos dos papéis examinados.
SELECT r.rolname AS papel, r.rolsuper AS superusuario, r.rolcreaterole AS pode_administrar_papeis,
       pg_has_role('rauvotech_app'::name, r.oid, 'USAGE') AS disponivel_sem_set_role,
       pg_get_userbyid(t.relowner) AS proprietario_tabela, r.oid = t.relowner AS possui_tabela,
       pg_get_userbyid(s.relowner) AS proprietario_sequencia, r.oid = s.relowner AS possui_sequencia,
       has_table_privilege(r.oid, t.oid, 'SELECT') AS leitura,
       ARRAY(SELECT p FROM unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
             WHERE has_table_privilege(r.oid, t.oid, p)) AS privilegios_proibidos_tabela,
       ARRAY(SELECT p FROM unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) p
             WHERE has_sequence_privilege(r.oid, s.oid, p)) AS privilegios_sequencia
FROM pg_roles r CROSS JOIN pg_class t CROSS JOIN pg_class s
WHERE t.oid = 'rauvotech.usuarios'::regclass AND s.oid = 'rauvotech.usuarios_id_seq'::regclass
  AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
ORDER BY papel;

SELECT r.rolname AS papel, c.attname AS coluna,
       has_column_privilege(r.oid, c.attrelid, c.attnum, 'SELECT') AS leitura,
       has_column_privilege(r.oid, c.attrelid, c.attnum, 'INSERT') AS insercao,
       has_column_privilege(r.oid, c.attrelid, c.attnum, 'UPDATE') AS atualizacao,
       has_column_privilege(r.oid, c.attrelid, c.attnum, 'REFERENCES') AS referencia
FROM pg_roles r CROSS JOIN pg_attribute c
WHERE c.attrelid = 'rauvotech.usuarios'::regclass AND c.attnum > 0 AND NOT c.attisdropped
  AND (r.rolname = 'rauvotech_app' OR pg_has_role('rauvotech_app'::name, r.oid, 'MEMBER'))
ORDER BY papel, c.attnum;

WITH objetos AS (
    SELECT t.oid::regclass AS objeto, t.relacl AS acl, NULL::name AS coluna FROM pg_class t
    WHERE t.oid IN ('rauvotech.usuarios'::regclass, 'rauvotech.usuarios_id_seq'::regclass)
    UNION ALL
    SELECT c.attrelid::regclass, c.attacl, c.attname FROM pg_attribute c
    WHERE c.attrelid = 'rauvotech.usuarios'::regclass AND c.attnum > 0 AND NOT c.attisdropped
)
SELECT o.objeto, o.coluna, a.privilege_type AS privilegio_publico
FROM objetos o CROSS JOIN LATERAL aclexplode(o.acl) a
WHERE a.grantee = 0
ORDER BY o.objeto, o.coluna, privilegio_publico;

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
