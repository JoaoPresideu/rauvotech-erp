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
GRANT DELETE ON TABLE
    rauvotech.clientes,
    rauvotech.fornecedores,
    rauvotech.categorias,
    rauvotech.produtos,
    rauvotech.servicos
TO rauvotech_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA rauvotech TO rauvotech_app;

COMMIT;
