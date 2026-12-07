"""HTTP routes for the AG-AUD integration contract.

Canonical routes live under ``/webhook/ag-aud*``; ``/health`` and ``/invoke``
remain available as undocumented aliases.  Every invoke path answers HTTP 200
with the contract envelope and writes one best-effort trace record.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .clock import APP_TZ, now_app
from .config import Settings, load_settings
from .contract import (
    INTERNAL_ERROR,
    INTERNAL_ERROR_MESSAGE,
    INVALID_REQUEST,
    LLM_ERROR,
    build_failed_response,
    classify_invocation,
)
from .models import AuditResponse
from .service import AiUnavailable, run_audit
from .trace import build_trace_store

logger = logging.getLogger(__name__)

INVOKE_PATHS = frozenset({"/webhook/ag-aud/invoke", "/invoke"})
MOCK_PATH = "/webhook/ag-aud-mock/invoke"
MAX_TRACE_BODY = 64 * 1024

router = APIRouter()
legacy_router = APIRouter(include_in_schema=False)


def health_body() -> dict[str, str]:
    return {"status": "ok", "agent_id": "AG-AUD"}


# ---------------------------------------------------------------------------
# Trace record
# ---------------------------------------------------------------------------


def _raw_body_for_trace(raw: bytes, parse_error: str | None) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace")[:MAX_TRACE_BODY]
    return {"raw_body": text, "parse_error": parse_error}


def _trace_record(
    *,
    response: AuditResponse,
    payload: Any,
    raw: bytes,
    parse_error: str | None,
) -> dict[str, Any]:
    if isinstance(payload, dict):
        input_payload: Any = payload
        iteration = payload.get("iteration")
        step = payload.get("step")
    else:
        input_payload = _raw_body_for_trace(raw, parse_error or "not_an_object")
        iteration = None
        step = None

    latency_ms = int(
        max(
            0.0,
            (response.finished_at - response.started_at).total_seconds() * 1000,
        )
    )
    return {
        "execution_id": response.execution_id,
        "iteration": iteration,
        "step": step,
        "agent_id": response.agent_id,
        "contract_version": response.contract_version,
        "input_payload": input_payload,
        "output_payload": response.output.model_dump(mode="json"),
        "data_sources": [source.model_dump() for source in response.data_sources],
        "warnings": response.warnings,
        "error": (
            response.error.model_dump(mode="json")
            if response.error is not None
            else None
        ),
        "status": response.status,
        "started_at": response.started_at.isoformat(),
        "finished_at": response.finished_at.isoformat(),
        "latency_ms": latency_ms,
    }


def _persist_trace(settings: Settings, record: dict[str, Any]) -> None:
    """Write the trace best-effort; never change the audit response."""

    result = build_trace_store(settings).append(record)
    if not result.written and result.errors:
        logger.warning("Trace could not be persisted: %s", ", ".join(result.errors))


# ---------------------------------------------------------------------------
# Invoke
# ---------------------------------------------------------------------------


async def _invoke(request: Request) -> JSONResponse:
    started_at = now_app()
    settings = load_settings()

    raw = await request.body()
    payload: Any = None
    parse_error: str | None = None
    if not raw.strip():
        parse_error = "empty_body"
    else:
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            parse_error = "invalid_json"

    request.state.started_at = started_at
    request.state.execution_id = (
        payload.get("execution_id") if isinstance(payload, dict) else None
    )

    if parse_error is not None:
        response = build_failed_response(
            execution_id="UNKNOWN",
            code=INVALID_REQUEST,
            message="La solicitud no es un objeto JSON v1.0 válido.",
            retryable=False,
            started_at=started_at,
        )
    else:
        classification = classify_invocation(payload, started_at=started_at)
        if classification.response is not None:
            response = classification.response
        else:
            try:
                response = await run_in_threadpool(
                    run_audit, classification.request, settings
                )
            except AiUnavailable as exc:
                response = build_failed_response(
                    execution_id=classification.request.execution_id,
                    code=LLM_ERROR,
                    message=str(exc),
                    retryable=exc.retryable,
                    started_at=started_at,
                )
            except Exception as exc:  # noqa: BLE001 - contract boundary
                logger.error(
                    "Unhandled invoke exception: %s (execution_id=%s)",
                    type(exc).__name__,
                    classification.request.execution_id,
                )
                response = build_failed_response(
                    execution_id=classification.request.execution_id,
                    code=INTERNAL_ERROR,
                    message=INTERNAL_ERROR_MESSAGE,
                    retryable=True,
                    started_at=started_at,
                )

    record = _trace_record(
        response=response,
        payload=payload,
        raw=raw,
        parse_error=parse_error,
    )
    _persist_trace(settings, record)

    return JSONResponse(
        status_code=200,
        content=response.model_dump(mode="json"),
    )


# ---------------------------------------------------------------------------
# Mock
# ---------------------------------------------------------------------------

MOCK_SCENARIOS = frozenset({"completed", "rejected", "failed", "needs_info"})


def _mock_execution_id(scenario: str, body: Any) -> str:
    if isinstance(body, dict):
        candidate = body.get("execution_id")
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    return f"MOCK-{scenario.upper()}"


def _mock_response(scenario: str, execution_id: str) -> AuditResponse:
    started = now_app()
    common = dict(execution_id=execution_id, started_at=started, finished_at=now_app())

    if scenario == "completed":
        return AuditResponse(
            status="completed",
            output={
                "veredicto": "APROBADO",
                "score": 100,
                "checks": [],
                "hallazgos": [],
                "return_to": None,
                "approval_id": "APP-MOCK-0001",
                "content_hash": "0" * 64,
                "content_signature": "0" * 64,
                "missing_info": [],
            },
            **common,
        )
    if scenario == "rejected":
        return AuditResponse(
            status="rejected",
            output={
                "veredicto": "RECHAZADO",
                "score": 70,
                "checks": [],
                "hallazgos": [
                    {
                        "criterio": "Mock",
                        "detalle": "Contenido de ejemplo rechazado.",
                        "severidad": "media",
                    }
                ],
                "return_to": "AG-COP",
                "approval_id": None,
                "content_hash": None,
                "content_signature": None,
                "missing_info": [],
            },
            **common,
        )
    if scenario == "failed":
        return AuditResponse(
            status="failed",
            output={"missing_info": []},
            error={
                "code": LLM_ERROR,
                "message": "Proveedor de IA no disponible (mock).",
                "retryable": True,
            },
            **common,
        )
    return AuditResponse(
        status="needs_info",
        output={"missing_info": ["input.copy.caption"]},
        **common,
    )


async def _mock(request: Request) -> JSONResponse:
    settings = load_settings()
    if not settings.mock_enabled:
        return JSONResponse(
            status_code=404,
            content={"detail": "mock endpoint disabled"},
        )

    raw = await request.body()
    body: Any = None
    if raw.strip():
        try:
            body = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = None

    candidate = request.query_params.get("scenario")
    if not candidate and isinstance(body, dict):
        candidate = body.get("scenario") or body.get("mock_scenario")
    scenario = candidate if candidate in MOCK_SCENARIOS else "completed"

    response = _mock_response(scenario, _mock_execution_id(scenario, body))
    return JSONResponse(
        status_code=200,
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------------------
# Canonical routes and legacy aliases
# ---------------------------------------------------------------------------


@router.get("/webhook/ag-aud/health")
def canonical_health() -> dict[str, str]:
    return health_body()


@router.post("/webhook/ag-aud/invoke")
async def canonical_invoke(request: Request) -> JSONResponse:
    return await _invoke(request)


@router.post("/webhook/ag-aud-mock/invoke")
async def mock_invoke(request: Request) -> JSONResponse:
    return await _mock(request)


@legacy_router.get("/health")
def legacy_health() -> dict[str, str]:
    return health_body()


@legacy_router.post("/invoke")
async def legacy_invoke(request: Request) -> JSONResponse:
    return await _invoke(request)
