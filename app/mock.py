"""Deterministic mock simulator for /webhook/ag-aud-mock/invoke.

Produces valid JSON v1.0 AG-AUD envelopes for section integration testing
without touching the database or calling external LLM providers.
"""

from __future__ import annotations

from typing import Any

from .config import Settings
from .models import (
    AuditError,
    AuditOutput,
    AuditResponse,
    CheckResult,
    DataSource,
    Hallazgo,
    now_ve,
)
from .signing import compute_content_hash, generate_approval_id, sign_content_hash

SEVEN_CRITERIA = (
    "Ortografía, Gramática y Claridad",
    "Coherencia Texto–Imagen–Idea",
    "Veracidad de Datos Comercial",
    "Alineación Estratégica y Audiencia",
    "Voz, Tono y Reglas de Marca",
    "Riesgo y Afirmaciones No Sustentadas",
    "Límites Técnicos de Instagram",
)


def _extract_str(raw: Any, *keys: str, default: str = "") -> str:
    current = raw
    for key in keys:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
    return current if isinstance(current, str) and current.strip() else default


def resolve_mock_scenario(raw_payload: Any, query_scenario: str | None) -> str:
    if query_scenario and query_scenario.strip():
        return query_scenario.strip().lower()
    if isinstance(raw_payload, dict):
        root_val = raw_payload.get("mock_scenario")
        if isinstance(root_val, str) and root_val.strip():
            return root_val.strip().lower()
        input_obj = raw_payload.get("input")
        if isinstance(input_obj, dict):
            nested_val = input_obj.get("mock_scenario")
            if isinstance(nested_val, str) and nested_val.strip():
                return nested_val.strip().lower()
    return "approved"


def _build_checks(failed_criterion: str | None = None, failed_evidence: str = "") -> list[CheckResult]:
    checks: list[CheckResult] = []
    for criterio in SEVEN_CRITERIA:
        if criterio == failed_criterion:
            checks.append(
                CheckResult(criterio=criterio, resultado="FAILED", evidencia=failed_evidence)
            )
        else:
            checks.append(
                CheckResult(
                    criterio=criterio,
                    resultado="PASSED",
                    evidencia="Verificación simulada aprobada (mock).",
                )
            )
    return checks


def build_mock_response(
    raw_payload: Any,
    settings: Settings,
    *,
    query_scenario: str | None = None,
) -> AuditResponse:
    """Build a contract-compliant mock AuditResponse for the requested scenario."""

    started_at = now_ve()
    execution_id = _extract_str(raw_payload, "execution_id", default="EXE-MOCK-0001")
    asset_url = _extract_str(
        raw_payload,
        "input",
        "borrador",
        "asset_url",
        default="https://cdn.example.com/mock/post.jpg",
    )
    caption = _extract_str(
        raw_payload,
        "input",
        "copy",
        "caption",
        default="Publicación de prueba simulada para integración.",
    )
    alt_text = _extract_str(
        raw_payload,
        "input",
        "borrador",
        "alt_text",
        default="",
    )
    scenario = resolve_mock_scenario(raw_payload, query_scenario)

    if scenario == "approved":
        content_hash = compute_content_hash(asset_url, caption, alt_text)
        return AuditResponse(
            execution_id=execution_id,
            status="completed",
            output=AuditOutput(
                veredicto="APROBADO",
                score=100,
                checks=_build_checks(),
                hallazgos=[],
                return_to=None,
                approval_id=generate_approval_id(started_at),
                content_hash=content_hash,
                content_signature=sign_content_hash(
                    content_hash, settings.resolved_signing_key
                ),
            ),
            data_sources=[DataSource(source="perfil_negocio.facts", ref="MOCK-FACT-001")],
            warnings=["Respuesta generada por ag-aud-mock (modo simulación)."],
            error=None,
            started_at=started_at,
            finished_at=now_ve(),
        )

    if scenario in {"rejected", "rejected_cop"}:
        criterio = "Veracidad de Datos Comercial"
        evidence = "Descuento simulado no coincide con el contexto vigente del perfil."
        return AuditResponse(
            execution_id=execution_id,
            status="rejected",
            output=AuditOutput(
                veredicto="RECHAZADO",
                score=76,
                checks=_build_checks(criterio, evidence),
                hallazgos=[Hallazgo(criterio=criterio, detalle=evidence, severidad="alta")],
                return_to="AG-COP",
                approval_id=None,
                content_hash=None,
                content_signature=None,
            ),
            data_sources=[DataSource(source="perfil_negocio.promociones", ref="MOCK-PROMO-001")],
            warnings=["Respuesta generada por ag-aud-mock (modo simulación)."],
            error=None,
            started_at=started_at,
            finished_at=now_ve(),
        )

    if scenario == "rejected_bor":
        criterio = "Coherencia Texto–Imagen–Idea"
        evidence = "El borrador visual no coincide con el copy ni incluye alt_text alineado."
        return AuditResponse(
            execution_id=execution_id,
            status="rejected",
            output=AuditOutput(
                veredicto="RECHAZADO",
                score=84,
                checks=_build_checks(criterio, evidence),
                hallazgos=[Hallazgo(criterio=criterio, detalle=evidence, severidad="media")],
                return_to="AG-BOR",
                approval_id=None,
                content_hash=None,
                content_signature=None,
            ),
            data_sources=[],
            warnings=["Respuesta generada por ag-aud-mock (modo simulación)."],
            error=None,
            started_at=started_at,
            finished_at=now_ve(),
        )

    if scenario == "rejected_est":
        criterio = "Alineación Estratégica y Audiencia"
        evidence = "La idea y el copy no reflejan el objetivo comercial definido en el brief."
        return AuditResponse(
            execution_id=execution_id,
            status="rejected",
            output=AuditOutput(
                veredicto="RECHAZADO",
                score=84,
                checks=_build_checks(criterio, evidence),
                hallazgos=[Hallazgo(criterio=criterio, detalle=evidence, severidad="media")],
                return_to="AG-EST",
                approval_id=None,
                content_hash=None,
                content_signature=None,
            ),
            data_sources=[],
            warnings=["Respuesta generada por ag-aud-mock (modo simulación)."],
            error=None,
            started_at=started_at,
            finished_at=now_ve(),
        )

    error_scenarios: dict[str, tuple[str, str, bool]] = {
        "failed_llm": (
            "LLM_ERROR",
            "Error simulado del proveedor LLM (HTTP 429 rate limit).",
            True,
        ),
        "rate_limit": (
            "LLM_ERROR",
            "Error simulado del proveedor LLM (HTTP 429 rate limit).",
            True,
        ),
        "429": (
            "LLM_ERROR",
            "Error simulado del proveedor LLM (HTTP 429 rate limit).",
            True,
        ),
        "failed_timeout": (
            "TIMEOUT",
            "Tiempo de espera agotado simulado en AG-AUD.",
            True,
        ),
        "timeout": (
            "TIMEOUT",
            "Tiempo de espera agotado simulado en AG-AUD.",
            True,
        ),
        "failed_input": (
            "INVALID_INPUT",
            "Solicitud simulada inválida según contrato JSON v1.0.",
            False,
        ),
        "invalid_input": (
            "INVALID_INPUT",
            "Solicitud simulada inválida según contrato JSON v1.0.",
            False,
        ),
        "failed_data_not_found": (
            "DATA_NOT_FOUND",
            "Rúbrica o datos de contexto requeridos no encontrados (simulado).",
            False,
        ),
        "data_not_found": (
            "DATA_NOT_FOUND",
            "Rúbrica o datos de contexto requeridos no encontrados (simulado).",
            False,
        ),
    }

    if scenario in error_scenarios:
        code, message, retryable = error_scenarios[scenario]
        return AuditResponse(
            execution_id=execution_id,
            status="failed",
            output=None,
            data_sources=[],
            warnings=["Respuesta generada por ag-aud-mock (modo simulación)."],
            error=AuditError(code=code, message=message, retryable=retryable),  # type: ignore[arg-type]
            started_at=started_at,
            finished_at=now_ve(),
        )

    return AuditResponse(
        execution_id=execution_id,
        status="failed",
        output=None,
        data_sources=[],
        warnings=[],
        error=AuditError(
            code="INVALID_INPUT",
            message=f"Escenario mock desconocido: '{scenario}'.",
            retryable=False,
        ),
        started_at=started_at,
        finished_at=now_ve(),
    )
