-- AG-AUD (Agente Auditor) — PostgreSQL / Neon / Supabase schema
-- Industry-agnostic persistence for parameterized rubrics, cryptographic
-- approvals (verified by AG-PUB), and full idempotent execution traces.

CREATE TABLE IF NOT EXISTS audit_rubrics (
    business_profile_id TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    approval_threshold INTEGER NOT NULL DEFAULT 85
        CHECK (approval_threshold BETWEEN 0 AND 100),
    weights JSONB NOT NULL,
    severe_criteria JSONB NOT NULL,
    extra_prohibited_terms JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_approvals (
    approval_id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    iteration INTEGER NOT NULL CHECK (iteration >= 1),
    business_profile_id TEXT,
    content_hash TEXT NOT NULL,
    content_signature TEXT NOT NULL,
    asset_url TEXT NOT NULL,
    veredicto TEXT NOT NULL CHECK (veredicto = 'APROBADO'),
    score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
    revoked BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_audit_approvals_execution
    ON audit_approvals (execution_id, iteration);

CREATE INDEX IF NOT EXISTS idx_audit_approvals_content_hash
    ON audit_approvals (content_hash);

CREATE TABLE IF NOT EXISTS audit_traces (
    id BIGSERIAL PRIMARY KEY,
    execution_id TEXT NOT NULL,
    iteration INTEGER NOT NULL CHECK (iteration >= 1),
    step INTEGER NOT NULL CHECK (step >= 1),
    agent_id TEXT NOT NULL DEFAULT 'AG-AUD',
    business_profile_id TEXT,
    user_request TEXT,
    input_hash TEXT NOT NULL,
    input_payload JSONB NOT NULL,
    output_payload JSONB,
    response_envelope JSONB NOT NULL,
    data_sources JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL CHECK (status IN ('completed', 'rejected', 'failed')),
    return_to TEXT CHECK (return_to IS NULL OR return_to IN ('AG-EST', 'AG-BOR', 'AG-COP')),
    approval_id TEXT REFERENCES audit_approvals (approval_id),
    error JSONB,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_audit_traces_idempotency UNIQUE (execution_id, iteration, input_hash)
);

CREATE INDEX IF NOT EXISTS idx_audit_traces_execution
    ON audit_traces (execution_id, iteration);

CREATE INDEX IF NOT EXISTS idx_audit_traces_profile
    ON audit_traces (business_profile_id, started_at DESC);
