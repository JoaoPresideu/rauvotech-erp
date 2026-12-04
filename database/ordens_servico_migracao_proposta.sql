BEGIN;

ALTER TABLE rauvotech.ordens_servico
    DROP CONSTRAINT ordens_servico_check1,
    ADD CONSTRAINT ordens_servico_entrega_cronologia_ck CHECK (entregue_em IS NULL OR (concluida_em IS NOT NULL AND entregue_em >= concluida_em)),
    ADD COLUMN revisao BIGINT NOT NULL DEFAULT 0 CHECK (revisao >= 0),
    ADD COLUMN cancelada_por BIGINT REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    ADD COLUMN motivo_cancelamento TEXT CHECK (btrim(motivo_cancelamento) <> ''),
    ADD CONSTRAINT ordens_servico_cancelamento_auditoria_ck CHECK ((situacao = 'cancelada' AND cancelada_por IS NOT NULL AND motivo_cancelamento IS NOT NULL)
           OR (situacao <> 'cancelada' AND cancelada_por IS NULL AND motivo_cancelamento IS NULL)) NOT VALID;

CREATE TABLE rauvotech.historico_ordens_servico (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ordem_servico_id BIGINT NOT NULL REFERENCES rauvotech.ordens_servico ON DELETE RESTRICT,
    usuario_id BIGINT NOT NULL REFERENCES rauvotech.usuarios ON DELETE RESTRICT,
    situacao_anterior TEXT,
    situacao_nova TEXT NOT NULL,
    ocorrida_em TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    observacao TEXT,
    CHECK (CASE
        WHEN situacao_anterior IS NULL THEN situacao_nova = 'aberta'
        WHEN situacao_nova = 'cancelada' THEN situacao_anterior IN
            ('aberta', 'em_diagnostico', 'aguardando_aprovacao', 'em_execucao', 'concluida')
        ELSE coalesce(situacao_nova = CASE situacao_anterior
            WHEN 'aberta' THEN 'em_diagnostico'
            WHEN 'em_diagnostico' THEN 'aguardando_aprovacao'
            WHEN 'aguardando_aprovacao' THEN 'em_execucao'
            WHEN 'em_execucao' THEN 'concluida'
            WHEN 'concluida' THEN 'entregue'
        END, false)
    END)
);
CREATE INDEX historico_os_ordem_data_idx
    ON rauvotech.historico_ordens_servico (ordem_servico_id, ocorrida_em, id);
CREATE UNIQUE INDEX historico_os_situacao_uidx
    ON rauvotech.historico_ordens_servico (ordem_servico_id, situacao_nova);

REVOKE ALL PRIVILEGES ON TABLE rauvotech.historico_ordens_servico FROM PUBLIC;
REVOKE ALL PRIVILEGES ON SEQUENCE rauvotech.historico_ordens_servico_id_seq FROM PUBLIC;

DO $$
DECLARE
    papel name;
BEGIN
    FOR papel IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE rauvotech.historico_ordens_servico FROM %I', papel);
        EXECUTE format('REVOKE ALL PRIVILEGES ON SEQUENCE rauvotech.historico_ordens_servico_id_seq FROM %I', papel);
    END LOOP;
END $$;

COMMIT;
