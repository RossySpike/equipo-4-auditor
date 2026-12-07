-- AG-AUD audit trace persistence (idempotent).
CREATE TABLE IF NOT EXISTS audit_trace (
    id               BIGSERIAL PRIMARY KEY,
    execution_id     TEXT        NOT NULL,
    iteration        INTEGER,
    step             INTEGER,
    agent_id         TEXT        NOT NULL,
    contract_version TEXT        NOT NULL,
    status           TEXT        NOT NULL,
    input_payload    JSONB       NOT NULL,
    output_payload   JSONB       NOT NULL,
    data_sources     JSONB       NOT NULL DEFAULT '[]'::jsonb,
    warnings         JSONB       NOT NULL DEFAULT '[]'::jsonb,
    error            JSONB,
    started_at       TIMESTAMPTZ NOT NULL,
    finished_at      TIMESTAMPTZ NOT NULL,
    latency_ms       INTEGER     NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS audit_trace_execution_id_idx
    ON audit_trace (execution_id);
CREATE INDEX IF NOT EXISTS audit_trace_created_at_idx
    ON audit_trace (created_at DESC);
