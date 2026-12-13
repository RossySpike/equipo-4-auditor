"""FastAPI entry point for the AG-AUD auditor service."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import __version__
from .config import load_settings
from .mock import build_mock_response
from .models import (
    AuditError,
    AuditRequest,
    AuditResponse,
    ErrorCode,
    VerifyRequest,
    VerifyResponse,
    now_ve,
)
from .schema_validator import validate_request_schema, validate_response_schema
from .service import run_audit
from .signing import (
    compute_content_hash,
    normalize_content_hash,
    verify_content_signature,
)
from .storage import build_audit_store, compute_input_hash
from .trace import append_trace, find_approval_in_trace

logger = logging.getLogger(__name__)

app = FastAPI(
    title="AG-AUD Auditor API",
    version=__version__,
    description=(
        "Agente Auditor (AG-AUD) genérico e independiente de la industria. "
        "Evalúa borrador, copy, brief y contexto de negocio bajo el contrato JSON v1.0."
    ),
)


def _extract_execution_id(raw: Any) -> str:
    if isinstance(raw, dict):
        value = raw.get("execution_id")
        if isinstance(value, str) and value.strip():
            return value
    return "UNKNOWN"


def _failed_envelope(
    *,
    execution_id: str,
    code: ErrorCode,
    message: str,
    retryable: bool,
    started_at=None,
) -> AuditResponse:
    start = started_at or now_ve()
    return AuditResponse(
        contract_version="1.0",
        execution_id=execution_id,
        agent_id="AG-AUD",
        status="failed",
        output=None,
        data_sources=[],
        warnings=[],
        error=AuditError(code=code, message=message, retryable=retryable),
        started_at=start,
        finished_at=now_ve(),
    )


def _json_200(response: AuditResponse) -> JSONResponse:
    dumped = response.model_dump(mode="json")
    schema_errors = validate_response_schema(dumped)
    if schema_errors:
        logger.error("Outgoing response failed schema validation: %s", schema_errors)
    return JSONResponse(status_code=200, content=dumped)


@app.get("/health")
@app.get("/webhook/ag-aud/health")
def health() -> dict[str, str]:
    """Liveness check. Never queries the database to avoid waking Neon compute."""

    return {
        "status": "ok",
        "agent_id": "AG-AUD",
        "version": __version__,
    }


@app.get("/webhook/ag-aud-mock/health")
def mock_health() -> dict[str, str]:
    """Liveness check for the mock simulator. Never queries the database."""

    return {
        "status": "ok",
        "agent_id": "AG-AUD",
        "mode": "mock",
        "version": __version__,
    }


@app.post("/webhook/ag-aud-mock/invoke", response_model=AuditResponse)
async def invoke_mock(http_request: Request) -> JSONResponse:
    """Stateless mock endpoint supporting `mock_scenario` for section integration."""

    raw_body = await http_request.body()
    try:
        raw_payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        raw_payload = {}

    settings = load_settings()
    query_scenario = http_request.query_params.get("mock_scenario")
    response = build_mock_response(raw_payload, settings, query_scenario=query_scenario)
    return _json_200(response)


@app.get("/webhook/ag-aud/traces/{execution_id}")
def get_execution_traces(execution_id: str) -> JSONResponse:
    """Read-only traceability lookup for an execution_id (used during defense)."""

    settings = load_settings()
    store = build_audit_store(settings)
    traces = store.get_traces_by_execution(execution_id)
    return JSONResponse(
        status_code=200,
        content={"execution_id": execution_id, "count": len(traces), "traces": traces},
    )


async def _handle_invoke(http_request: Request) -> JSONResponse:
    started_at = now_ve()
    raw_body = await http_request.body()

    try:
        raw_payload = json.loads(raw_body.decode("utf-8")) if raw_body else None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _json_200(
            _failed_envelope(
                execution_id="UNKNOWN",
                code="INVALID_INPUT",
                message=f"Cuerpo JSON inválido: {exc}",
                retryable=False,
                started_at=started_at,
            )
        )

    execution_id = _extract_execution_id(raw_payload)
    schema_errors = validate_request_schema(raw_payload)
    if schema_errors:
        return _json_200(
            _failed_envelope(
                execution_id=execution_id,
                code="INVALID_INPUT",
                message="Error de esquema JSON v1.0: " + "; ".join(schema_errors[:5]),
                retryable=False,
                started_at=started_at,
            )
        )

    try:
        audit_request = AuditRequest.model_validate(raw_payload)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in exc.errors()[:5]
        )
        return _json_200(
            _failed_envelope(
                execution_id=execution_id,
                code="INVALID_INPUT",
                message=f"Solicitud inválida: {details}",
                retryable=False,
                started_at=started_at,
            )
        )

    settings = load_settings()
    store = build_audit_store(settings)
    input_hash = compute_input_hash(audit_request)

    try:
        cached = store.get_idempotent_response(
            audit_request.execution_id,
            audit_request.iteration,
            input_hash,
        )
    except Exception:  # noqa: BLE001 - DB lookup failure degrades gracefully
        logger.warning("Idempotency lookup unavailable; proceeding with fresh audit")
        cached = None

    if cached is not None:
        append_trace(
            settings.trace_path,
            {
                "execution_id": cached.execution_id,
                "iteration": audit_request.iteration,
                "step": audit_request.step,
                "agent_id": audit_request.agent_id,
                "business_profile_id": audit_request.business_profile_id,
                "user_request": audit_request.user_request,
                "input_payload": audit_request.model_dump(mode="json", by_alias=True),
                "output_payload": (
                    cached.output.model_dump(mode="json") if cached.output else None
                ),
                "data_sources": [source.model_dump() for source in cached.data_sources],
                "status": cached.status,
                "error": cached.error.model_dump() if cached.error else None,
                "idempotent_replay": True,
                "started_at": cached.started_at.isoformat(),
                "finished_at": cached.finished_at.isoformat(),
            },
        )
        return _json_200(cached)

    try:
        rubric = store.get_rubric(audit_request.business_profile_id)
    except Exception:  # noqa: BLE001
        logger.warning("Rubric lookup unavailable; using default settings")
        rubric = None

    try:
        response = run_audit(audit_request, settings, rubric=rubric)
    except Exception as exc:  # noqa: BLE001 - contract requires HTTP 200 always
        logger.exception("Unhandled error during AG-AUD invocation")
        return _json_200(
            _failed_envelope(
                execution_id=audit_request.execution_id,
                code="EXTERNAL_API_ERROR",
                message=f"Error interno procesando la auditoría: {type(exc).__name__}",
                retryable=True,
                started_at=started_at,
            )
        )

    try:
        store.save_audit_result(audit_request, input_hash, response)
    except Exception:  # noqa: BLE001 - never drop HTTP 200 audit verdict on trace DB glitch
        logger.exception("Failed persisting audit trace/approval to database")

    append_trace(
        settings.trace_path,
        {
            "execution_id": response.execution_id,
            "iteration": audit_request.iteration,
            "step": audit_request.step,
            "agent_id": audit_request.agent_id,
            "business_profile_id": audit_request.business_profile_id,
            "user_request": audit_request.user_request,
            "input_payload": audit_request.model_dump(mode="json", by_alias=True),
            "output_payload": (
                response.output.model_dump(mode="json") if response.output else None
            ),
            "data_sources": [source.model_dump() for source in response.data_sources],
            "status": response.status,
            "error": response.error.model_dump() if response.error else None,
            "started_at": response.started_at.isoformat(),
            "finished_at": response.finished_at.isoformat(),
        },
    )
    return _json_200(response)


@app.post("/invoke", response_model=AuditResponse)
@app.post("/webhook/ag-aud/invoke", response_model=AuditResponse)
async def invoke(http_request: Request) -> JSONResponse:
    return await _handle_invoke(http_request)


@app.post("/verify", response_model=VerifyResponse)
@app.post("/webhook/ag-aud/verify", response_model=VerifyResponse)
async def verify_approval(http_request: Request) -> JSONResponse:
    """Verify an approval_id and content_hash before AG-PUB publishes to Instagram."""

    now = now_ve()
    raw_body = await http_request.body()
    try:
        raw_payload = json.loads(raw_body.decode("utf-8")) if raw_body else None
        req = VerifyRequest.model_validate(raw_payload)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        resp = VerifyResponse(
            valid=False,
            approval_id=(
                raw_payload.get("approval_id", "")
                if isinstance(locals().get("raw_payload"), dict)
                and isinstance(raw_payload.get("approval_id"), str)
                else ""
            ),
            execution_id=None,
            expected_content_hash="",
            signature_valid=None,
            reason=f"Solicitud de verificación inválida: {exc}",
            verified_at=now,
        )
        return JSONResponse(status_code=200, content=resp.model_dump(mode="json"))

    settings = load_settings()
    store = build_audit_store(settings)
    recomputed_hash = compute_content_hash(
        req.asset_url,
        req.caption,
        req.alt_text,
    )

    stored_hash = ""
    execution_id: str | None = None
    revoked = False
    found = False

    try:
        approval = store.get_approval(req.approval_id)
    except Exception:  # noqa: BLE001
        approval = None

    if approval is not None:
        found = True
        stored_hash = approval.content_hash
        execution_id = approval.execution_id
        revoked = approval.revoked
    else:
        record = find_approval_in_trace(settings.trace_path, req.approval_id)
        if record is not None:
            found = True
            stored_output = record.get("output_payload") or {}
            stored_hash = stored_output.get("content_hash") or ""
            execution_id = record.get("execution_id")

    if not found:
        resp = VerifyResponse(
            valid=False,
            approval_id=req.approval_id,
            execution_id=None,
            expected_content_hash=recomputed_hash,
            signature_valid=None,
            reason="approval_id no encontrado en el registro de aprobaciones.",
            verified_at=now,
        )
        return JSONResponse(status_code=200, content=resp.model_dump(mode="json"))

    if revoked:
        resp = VerifyResponse(
            valid=False,
            approval_id=req.approval_id,
            execution_id=execution_id,
            expected_content_hash=stored_hash,
            signature_valid=None,
            reason="La aprobación fue revocada y no puede publicarse.",
            verified_at=now,
        )
        return JSONResponse(status_code=200, content=resp.model_dump(mode="json"))

    if normalize_content_hash(stored_hash) != normalize_content_hash(recomputed_hash):
        resp = VerifyResponse(
            valid=False,
            approval_id=req.approval_id,
            execution_id=execution_id,
            expected_content_hash=stored_hash,
            signature_valid=None,
            reason="El contenido recibido no coincide con el content_hash aprobado.",
            verified_at=now,
        )
        return JSONResponse(status_code=200, content=resp.model_dump(mode="json"))

    if req.content_hash is not None and normalize_content_hash(req.content_hash) != normalize_content_hash(stored_hash):
        resp = VerifyResponse(
            valid=False,
            approval_id=req.approval_id,
            execution_id=execution_id,
            expected_content_hash=stored_hash,
            signature_valid=None,
            reason="El content_hash proporcionado no coincide con el hash aprobado.",
            verified_at=now,
        )
        return JSONResponse(status_code=200, content=resp.model_dump(mode="json"))

    sig_valid: bool | None = None
    if req.content_signature is not None:
        sig_valid = verify_content_signature(
            stored_hash, req.content_signature, settings.resolved_signing_key
        )
        if not sig_valid:
            resp = VerifyResponse(
                valid=False,
                approval_id=req.approval_id,
                execution_id=execution_id,
                expected_content_hash=stored_hash,
                signature_valid=False,
                reason="La firma HMAC content_signature no es válida.",
                verified_at=now,
            )
            return JSONResponse(status_code=200, content=resp.model_dump(mode="json"))

    resp = VerifyResponse(
        valid=True,
        approval_id=req.approval_id,
        execution_id=execution_id,
        expected_content_hash=stored_hash,
        signature_valid=sig_valid,
        reason="Aprobación e integridad de contenido verificadas.",
        verified_at=now,
    )
    return JSONResponse(status_code=200, content=resp.model_dump(mode="json"))
