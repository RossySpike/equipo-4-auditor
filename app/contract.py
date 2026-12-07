"""Contract boundary: classify invocations and build non-decision envelopes.

The HTTP layer must answer ``200`` with the contract envelope for every request
that reaches an invoke route.  This module owns that translation:

* malformed envelopes become ``failed`` / ``INVALID_REQUEST``;
* missing business data becomes ``needs_info`` plus ``output.missing_info``;
* the strict :class:`AuditRequest` model remains the source of truth for the
  deterministic engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from .clock import now_app
from .models import (
    AuditError,
    AuditOutput,
    AuditRequest,
    AuditResponse,
)

INVALID_REQUEST = "INVALID_REQUEST"
LLM_ERROR = "LLM_ERROR"
INTERNAL_ERROR = "INTERNAL_ERROR"

INVALID_REQUEST_MESSAGE = "La solicitud no cumple el contrato JSON v1.0."
INTERNAL_ERROR_MESSAGE = "Error interno al procesar la invocación."
UNKNOWN_EXECUTION_ID = "UNKNOWN"

SECTION_PATHS = (
    "input.brief",
    "input.borrador",
    "input.copy",
    "input.context_pack",
)

REQUIRED_SECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "brief": ("objetivo", "audiencia"),
    "borrador": ("asset_url",),
    "copy": ("caption",),
    "context_pack": (),
}

# Canonical order used by the orchestrator and asserted by the contract tests.
MISSING_INFO_ORDER = (
    "input.brief",
    "input.brief.objetivo",
    "input.brief.audiencia",
    "input.borrador",
    "input.borrador.asset_url",
    "input.copy",
    "input.copy.caption",
    "input.context_pack",
)

REQUIRED_ENVELOPE_FIELDS = (
    "contract_version",
    "execution_id",
    "step",
    "iteration",
    "agent_id",
)


@dataclass
class Classification:
    """One of the four contract outcomes derived from a raw payload."""

    request: AuditRequest | None = None
    response: AuditResponse | None = None
    missing_info: list[str] = field(default_factory=list)

    @property
    def is_auditable(self) -> bool:
        return self.request is not None


def _execution_id(payload: Any) -> str:
    if isinstance(payload, dict):
        value = payload.get("execution_id")
        if isinstance(value, str) and value.strip():
            return value
    return UNKNOWN_EXECUTION_ID


def _failed(
    execution_id: str,
    started_at: datetime,
    *,
    code: str = INVALID_REQUEST,
    message: str = INVALID_REQUEST_MESSAGE,
    retryable: bool = False,
) -> AuditResponse:
    return build_failed_response(
        execution_id=execution_id,
        code=code,
        message=message,
        retryable=retryable,
        started_at=started_at,
    )


def missing_business_fields(payload: Any) -> list[str]:
    """Return the missing business paths in canonical order.

    A missing section is reported as the section path only; nested fields are
    checked only when the section exists as a JSON object.  An empty
    ``context_pack`` is auditable and therefore never reported as missing.
    """

    if not isinstance(payload, dict):
        return list(SECTION_PATHS)

    input_obj = payload.get("input")
    if not isinstance(input_obj, dict):
        return list(SECTION_PATHS)

    missing: list[str] = []
    for section in ("brief", "borrador", "copy", "context_pack"):
        value = input_obj.get(section)
        if not isinstance(value, dict):
            missing.append(f"input.{section}")
            continue
        for field_name in REQUIRED_SECTION_FIELDS[section]:
            if field_name not in value:
                missing.append(f"input.{section}.{field_name}")
    return missing


def classify_invocation(
    payload: Any,
    *,
    started_at: datetime | None = None,
) -> Classification:
    """Classify a parsed JSON payload into one contract outcome.

    Order is intentional: syntax was validated by the route, then envelope,
    then business completeness, then strict Pydantic validation.
    """

    started = started_at or now_app()
    execution_id = _execution_id(payload)

    if not isinstance(payload, dict):
        return Classification(
            response=_failed(execution_id, started),
        )

    for name in REQUIRED_ENVELOPE_FIELDS:
        if name not in payload:
            return Classification(response=_failed(execution_id, started))

    if payload.get("contract_version") != "1.0":
        return Classification(response=_failed(execution_id, started))

    if payload.get("agent_id") != "AG-AUD":
        return Classification(response=_failed(execution_id, started))

    raw_execution_id = payload.get("execution_id")
    if not isinstance(raw_execution_id, str) or not raw_execution_id.strip():
        return Classification(response=_failed(execution_id, started))

    missing = missing_business_fields(payload)
    if missing:
        return Classification(
            response=build_needs_info_response(
                execution_id=execution_id,
                missing_info=missing,
                started_at=started,
            ),
            missing_info=missing,
        )

    try:
        request = AuditRequest.model_validate(payload)
    except ValidationError:
        return Classification(response=_failed(execution_id, started))

    return Classification(request=request)


def build_failed_response(
    *,
    execution_id: str,
    code: str,
    message: str,
    retryable: bool,
    started_at: datetime | None = None,
) -> AuditResponse:
    started = started_at or now_app()
    return AuditResponse(
        execution_id=execution_id or UNKNOWN_EXECUTION_ID,
        status="failed",
        output=AuditOutput(),
        error=AuditError(code=code, message=message, retryable=retryable),
        started_at=started,
        finished_at=now_app(),
    )


def build_needs_info_response(
    *,
    execution_id: str,
    missing_info: list[str],
    started_at: datetime | None = None,
) -> AuditResponse:
    started = started_at or now_app()
    ordered = [path for path in MISSING_INFO_ORDER if path in missing_info]
    ordered.extend(path for path in missing_info if path not in ordered)
    return AuditResponse(
        execution_id=execution_id or UNKNOWN_EXECUTION_ID,
        status="needs_info",
        output=AuditOutput(missing_info=ordered),
        started_at=started,
        finished_at=now_app(),
    )
