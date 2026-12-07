-- AG-AUD (Agente Auditor) — Operational & defense traceability queries

-- 1. Reconstruct full audit trail for one WhatsApp-to-Instagram execution
SELECT
    execution_id,
    iteration,
    step,
    business_profile_id,
    status,
    return_to,
    approval_id,
    output_payload ->> 'veredicto' AS veredicto,
    (output_payload ->> 'score')::int AS score,
    data_sources,
    started_at AT TIME ZONE 'America/Caracas' AS started_at_ve,
    finished_at AT TIME ZONE 'America/Caracas' AS finished_at_ve
FROM audit_traces
WHERE execution_id = 'EXE-0007'
ORDER BY iteration ASC, started_at ASC;

-- 2. Verify an approval_id and content_hash (used by AG-PUB before publishing)
SELECT
    approval_id,
    execution_id,
    business_profile_id,
    content_hash,
    content_signature,
    score,
    revoked,
    created_at AT TIME ZONE 'America/Caracas' AS created_at_ve
FROM audit_approvals
WHERE approval_id = 'APP-20261111-00000000'
  AND revoked = FALSE;

-- 3. Resolve active rubric for a business_profile_id (with DEFAULT fallback)
SELECT
    business_profile_id,
    approval_threshold,
    weights,
    severe_criteria,
    extra_prohibited_terms
FROM audit_rubrics
WHERE business_profile_id IN ('BP-001', 'DEFAULT')
ORDER BY CASE WHEN business_profile_id = 'DEFAULT' THEN 1 ELSE 0 END
LIMIT 1;

-- 4. Summary of verdicts and return_to routing across executions
SELECT
    status,
    COALESCE(return_to, 'AG-PUB') AS next_agent,
    COUNT(*) AS total_audits,
    ROUND(AVG((output_payload ->> 'score')::numeric), 2) AS avg_score
FROM audit_traces
GROUP BY status, COALESCE(return_to, 'AG-PUB')
ORDER BY total_audits DESC;
