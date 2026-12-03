-- Migração para instalações anteriores à auditoria de Compras. Aplicação manual.
BEGIN;

ALTER TABLE rauvotech.compras
    ADD COLUMN cancelada_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    ADD COLUMN motivo_cancelamento TEXT,
    ADD CONSTRAINT compras_auditoria_cancelamento CHECK (
        (cancelada_por IS NULL AND motivo_cancelamento IS NULL)
        OR (situacao = 'cancelada' AND cancelada_por IS NOT NULL
            AND motivo_cancelamento IS NOT NULL AND motivo_cancelamento ~ '[^[:space:]]')
    );

-- NOT VALID preserva cancelamentos anteriores e exige auditoria nas próximas gravações.
ALTER TABLE rauvotech.compras
    ADD CONSTRAINT compras_cancelamento_auditado CHECK (
        situacao <> 'cancelada' OR (cancelada_por IS NOT NULL AND motivo_cancelamento IS NOT NULL)
    ) NOT VALID;

-- Valide esta restrição posteriormente somente se todos os cancelamentos antigos tiverem auditoria comprovada.
COMMIT;
