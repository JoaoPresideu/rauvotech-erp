-- Migração para instalações anteriores à auditoria de Vendas. Aplicação manual.
BEGIN;

-- A restrição antiga aplicava pedido_em IS NOT NULL mesmo quando faturada_em era nula.
ALTER TABLE rauvotech.vendas
    DROP CONSTRAINT vendas_check1,
    ADD CONSTRAINT vendas_faturamento_cronologia CHECK (
        faturada_em IS NULL OR (pedido_em IS NOT NULL AND faturada_em >= pedido_em)
    ),
    ADD COLUMN cancelada_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    ADD COLUMN motivo_cancelamento TEXT,
    ADD CONSTRAINT vendas_auditoria_cancelamento CHECK (
        (cancelada_por IS NULL AND motivo_cancelamento IS NULL)
        OR (situacao = 'cancelada' AND cancelada_por IS NOT NULL
            AND motivo_cancelamento IS NOT NULL AND motivo_cancelamento ~ '[^[:space:]]')
    );

-- NOT VALID preserva cancelamentos anteriores e exige auditoria nas próximas gravações.
ALTER TABLE rauvotech.vendas
    ADD CONSTRAINT vendas_cancelamento_auditado CHECK (
        situacao <> 'cancelada' OR (cancelada_por IS NOT NULL AND motivo_cancelamento IS NOT NULL)
    ) NOT VALID;

-- Valide esta restrição posteriormente somente se todos os cancelamentos antigos tiverem auditoria comprovada.
COMMIT;
