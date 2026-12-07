-- AG-AUD (Agente Auditor) — Industry-agnostic seed rubrics
-- No industry-specific names, products, or hardcoded brand data are stored here.

INSERT INTO audit_rubrics (
    business_profile_id,
    description,
    approval_threshold,
    weights,
    severe_criteria,
    extra_prohibited_terms
)
VALUES (
    'DEFAULT',
    'Rúbrica base genérica aplicable a cualquier industria.',
    85,
    '{
        "Ortografía, Gramática y Claridad": 10,
        "Coherencia Texto–Imagen–Idea": 16,
        "Veracidad de Datos Comercial": 24,
        "Alineación Estratégica y Audiencia": 16,
        "Voz, Tono y Reglas de Marca": 12,
        "Riesgo y Afirmaciones No Sustentadas": 12,
        "Límites Técnicos de Instagram": 10
    }'::jsonb,
    '[
        "Veracidad de Datos Comercial",
        "Riesgo y Afirmaciones No Sustentadas",
        "Límites Técnicos de Instagram"
    ]'::jsonb,
    '[]'::jsonb
)
ON CONFLICT (business_profile_id) DO NOTHING;

INSERT INTO audit_rubrics (
    business_profile_id,
    description,
    approval_threshold,
    weights,
    severe_criteria,
    extra_prohibited_terms
)
VALUES (
    'BP-STRICT-REGULATED',
    'Rúbrica estricta de ejemplo para sectores regulados (salud, banca, educación).',
    92,
    '{
        "Ortografía, Gramática y Claridad": 10,
        "Coherencia Texto–Imagen–Idea": 14,
        "Veracidad de Datos Comercial": 26,
        "Alineación Estratégica y Audiencia": 14,
        "Voz, Tono y Reglas de Marca": 12,
        "Riesgo y Afirmaciones No Sustentadas": 14,
        "Límites Técnicos de Instagram": 10
    }'::jsonb,
    '[
        "Veracidad de Datos Comercial",
        "Voz, Tono y Reglas de Marca",
        "Riesgo y Afirmaciones No Sustentadas",
        "Límites Técnicos de Instagram"
    ]'::jsonb,
    '["cura garantizada", "sin efectos secundarios", "ganancia asegurada"]'::jsonb
)
ON CONFLICT (business_profile_id) DO NOTHING;
