"""FastAPI entry point for the AG-AUD auditor service."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__
from .config import load_settings
from .contract import INTERNAL_ERROR, INTERNAL_ERROR_MESSAGE, build_failed_response
from .routes import INVOKE_PATHS, legacy_router, router

LATENCY_HEADER = "X-Audit-Latency-Ms"


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Fail fast in production when required secrets are missing."""

    settings = load_settings()
    if settings.env == "production":
        if settings.signing_key is None:
            raise RuntimeError(
                "AUDITOR_SIGNING_KEY es obligatoria en producción."
            )
        if settings.database_url is None and not settings.allow_ephemeral_trace:
            raise RuntimeError(
                "AUDITOR_DATABASE_URL es obligatoria en producción "
                "(o configure AUDITOR_ALLOW_EPHEMERAL_TRACE=true)."
            )
    yield


app = FastAPI(
    title="AG-AUD Auditor API",
    version=__version__,
    description=(
        "Agente Auditor (AG-AUD) del Retail Content Factory. "
        "Evalúa borrador, copy, brief y contexto de negocio bajo el contrato JSON v1.0."
    ),
    lifespan=lifespan,
)


@app.middleware("http")
async def latency_middleware(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    if request.url.path in INVOKE_PATHS:
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        response.headers[LATENCY_HEADER] = str(elapsed_ms)
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Only invoke paths turn unexpected failures into a contract envelope."""

    if request.url.path not in INVOKE_PATHS:
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal Server Error"},
        )

    execution_id = getattr(request.state, "execution_id", None) or "UNKNOWN"
    started_at = getattr(request.state, "started_at", None)
    response = build_failed_response(
        execution_id=execution_id,
        code=INTERNAL_ERROR,
        message=INTERNAL_ERROR_MESSAGE,
        retryable=True,
        started_at=started_at,
    )
    return JSONResponse(status_code=200, content=response.model_dump(mode="json"))


app.include_router(router)
app.include_router(legacy_router)
