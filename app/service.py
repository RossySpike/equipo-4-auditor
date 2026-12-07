"""Audit orchestration: checks -> optional Gemini review -> score -> verdict."""

from __future__ import annotations

import logging
from dataclasses import replace

from .checks import CheckOutcome, run_checks
from .config import Settings
from .gemini import (
    AuditAI,
    LLMRateLimitError,
    OpenRouterAuditor,
    build_gemini_auditor,
    reconcile_outcomes,
)
from .models import (
    AuditError,
    AuditOutput,
    AuditRequest,
    AuditResponse,
    CheckResult,
    DataSource,
    Hallazgo,
    now_ve,
)
from .signing import (
    compute_content_hash,
    generate_approval_id,
    sign_content_hash,
)
from .storage import ProfileRubric

logger = logging.getLogger(__name__)

ROUTING_PRIORITY = ("AG-EST", "AG-BOR", "AG-COP")


def _select_return_to(outcomes: list[CheckOutcome]) -> str:
    failed = [outcome for outcome in outcomes if not outcome.passed]
    for route in ROUTING_PRIORITY:
        if any(outcome.route == route for outcome in failed):
            return route
    return "AG-COP"


def _dedupe_sources(outcomes: list[CheckOutcome]) -> list[DataSource]:
    seen: set[tuple[str, str]] = set()
    sources: list[DataSource] = []
    for outcome in outcomes:
        for source in outcome.data_sources:
            key = (source.source, source.ref)
            if key not in seen:
                seen.add(key)
                sources.append(source)
    return sources


def _apply_rubric(
    outcomes: list[CheckOutcome],
    request: AuditRequest,
    rubric: ProfileRubric,
) -> list[CheckOutcome]:
    """Apply profile-specific weights, severe criteria, and extra prohibited terms."""

    severe_set = set(rubric.severe_criteria)
    auditable_text = (
        f"{request.input.copy_payload.caption} "
        f"{request.input.borrador.texto_en_imagen or ''}"
    ).lower()
    extra_found = [
        term
        for term in rubric.extra_prohibited_terms
        if term.strip() and term.lower() in auditable_text
    ]

    adjusted: list[CheckOutcome] = []
    for outcome in outcomes:
        weight = rubric.weights.get(outcome.criterio, outcome.weight)
        severe = outcome.criterio in severe_set
        updated = replace(outcome, weight=weight, severe=severe)

        if outcome.criterio == "Voz, Tono y Reglas de Marca" and extra_found:
            quoted = ", ".join(f"'{term}'" for term in extra_found)
            extra_msg = f"Términos prohibidos por rúbrica del perfil: {quoted}."
            evidence = extra_msg if updated.passed else f"{updated.evidencia} {extra_msg}"
            finding = (
                f"Eliminar términos prohibidos por la rúbrica: {quoted}."
                if updated.passed
                else f"{updated.hallazgo or updated.evidencia} {extra_msg}"
            )
            updated = replace(
                updated,
                passed=False,
                evidencia=evidence,
                hallazgo=finding,
            )
        adjusted.append(updated)
    return adjusted


def run_audit(
    request: AuditRequest,
    settings: Settings,
    ai_auditor: AuditAI | None = None,
    rubric: ProfileRubric | None = None,
) -> AuditResponse:
    """Evaluate one invocation and build the contract response."""

    started_at = now_ve()
    outcomes = run_checks(request)
    if rubric is not None:
        outcomes = _apply_rubric(outcomes, request, rubric)

    warnings: list[str] = []
    if settings.using_development_key:
        warnings.append(
            "AUDITOR_SIGNING_KEY no está configurada; se usa una clave de desarrollo."
        )

    if settings.ai_enabled:
        auditor = ai_auditor or build_gemini_auditor(settings)
        if auditor is None:
            warnings.append(
                "AUDITOR_AI_ENABLED está activo pero AI_KEY no está configurada; "
                "se usó la auditoría determinista."
            )
        else:
            try:
                outcomes = reconcile_outcomes(outcomes, auditor.review(request))
            except LLMRateLimitError:
                logger.warning("LLM provider rate limit (HTTP 429)")
                return AuditResponse(
                    execution_id=request.execution_id,
                    status="failed",
                    output=None,
                    data_sources=_dedupe_sources(outcomes),
                    warnings=warnings,
                    error=AuditError(
                        code="LLM_ERROR",
                        message="Límite de tasa del proveedor de IA alcanzado (HTTP 429).",
                        retryable=True,
                    ),
                    started_at=started_at,
                    finished_at=now_ve(),
                )
            except Exception as exc:  # noqa: BLE001 - fallback is the contract
                provider_label = "OpenRouter" if isinstance(auditor, OpenRouterAuditor) else "Gemini"
                logger.warning("%s audit unavailable: %s", provider_label, type(exc).__name__)
                warnings.append(
                    f"La revisión con {provider_label} no está disponible; "
                    "se usó la auditoría determinista."
                )

    penalty = sum(outcome.weight for outcome in outcomes if not outcome.passed)
    score = max(0, 100 - penalty)
    severe_failure = any(not outcome.passed and outcome.severe for outcome in outcomes)
    threshold = rubric.approval_threshold if rubric is not None else settings.approval_threshold
    approved = score >= threshold and not severe_failure

    checks = [
        CheckResult(
            criterio=outcome.criterio,
            resultado="PASSED" if outcome.passed else "FAILED",
            evidencia=outcome.evidencia,
        )
        for outcome in outcomes
    ]
    hallazgos = [
        Hallazgo(
            criterio=outcome.criterio,
            detalle=outcome.hallazgo or outcome.evidencia,
            severidad="alta" if outcome.severe else "media",
        )
        for outcome in outcomes
        if not outcome.passed
    ]

    copy_payload = request.input.copy_payload
    if approved:
        content_hash = compute_content_hash(
            request.input.borrador.asset_url,
            copy_payload.caption,
            separator=settings.hash_separator,
        )
        output = AuditOutput(
            veredicto="APROBADO",
            score=score,
            checks=checks,
            hallazgos=hallazgos,
            return_to=None,
            approval_id=generate_approval_id(started_at),
            content_hash=content_hash,
            content_signature=sign_content_hash(
                content_hash, settings.resolved_signing_key
            ),
        )
        status = "completed"
    else:
        output = AuditOutput(
            veredicto="RECHAZADO",
            score=score,
            checks=checks,
            hallazgos=hallazgos,
            return_to=_select_return_to(outcomes),
            approval_id=None,
            content_hash=None,
            content_signature=None,
        )
        status = "rejected"

    sources = _dedupe_sources(outcomes)
    if rubric is not None and rubric.from_db:
        rubric_source = DataSource(source="auditor.rubrica", ref=rubric.business_profile_id)
        if all((s.source, s.ref) != (rubric_source.source, rubric_source.ref) for s in sources):
            sources.append(rubric_source)

    return AuditResponse(
        execution_id=request.execution_id,
        status=status,
        output=output,
        data_sources=sources,
        warnings=warnings,
        error=None,
        started_at=started_at,
        finished_at=now_ve(),
    )
