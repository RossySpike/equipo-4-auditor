"""Pydantic models for the AG-AUD JSON v1.0 contract."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

VENEZUELA_TZ = timezone(timedelta(hours=-4))

ErrorCode = Literal[
    "TIMEOUT",
    "INVALID_INPUT",
    "DATA_NOT_FOUND",
    "LLM_ERROR",
    "EXTERNAL_API_ERROR",
]


def now_ve() -> datetime:
    """Return the current timestamp with explicit -04:00 offset."""

    return datetime.now(VENEZUELA_TZ)


class Brief(BaseModel):
    """Strategic brief produced by AG-EST."""

    model_config = ConfigDict(extra="allow")

    idea_id: str | None = None
    objetivo: str | dict[str, Any] | list[Any] | None = ""
    mensaje_clave: str | None = None
    cta: str | None = None
    audiencia: str | dict[str, Any] | list[Any] | None = ""
    tono: str | dict[str, Any] | None = None
    restricciones: dict[str, Any] | list[Any] | str | None = None


class Borrador(BaseModel):
    """Visual draft produced by AG-BOR."""

    model_config = ConfigDict(extra="allow")

    asset_url: str = Field(min_length=1)
    alt_text: str = ""
    concepto_visual: str | dict[str, Any] | None = None
    formato: str | dict[str, Any] | None = None
    texto_en_imagen: str | None = None

    @field_validator("alt_text", mode="before")
    @classmethod
    def _none_alt_text_is_empty(cls, value: Any) -> Any:
        return "" if value is None else value


class CopyPayload(BaseModel):
    """Copy produced by AG-COP."""

    model_config = ConfigDict(extra="allow")

    caption: str
    hashtags: list[str] = Field(default_factory=list)
    facts_used: list[str] = Field(default_factory=list)
    hook: str | None = None
    cta: str | None = None


class ContextPack(BaseModel):
    """Business context supplied by AG-CTX.

    Promotions and facts accept strings (as shown in the project docs) or
    objects (as other teams may send) so the contract stays forward-compatible.
    """

    model_config = ConfigDict(extra="allow")

    empresa: str | dict[str, Any] | None = None
    industria: str | None = None
    objetivos: str | dict[str, Any] | list[Any] | None = None
    promociones: list[str | dict[str, Any]] = Field(default_factory=list)
    catalogo: list[str | dict[str, Any]] = Field(default_factory=list)
    items_foco: list[str | dict[str, Any]] = Field(default_factory=list)
    facts: list[str | dict[str, Any]] = Field(default_factory=list)
    reglas_marca: dict[str, Any] | list[Any] | str | None = None
    restricciones: dict[str, Any] | list[Any] | str | None = None
    palabras_prohibidas: list[str] = Field(default_factory=list)
    tono: str | dict[str, Any] | None = None


class AuditInput(BaseModel):
    """The `input` object of an audit invocation."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    brief: Brief
    borrador: Borrador
    copy_payload: CopyPayload = Field(alias="copy")
    context_pack: ContextPack


class AuditRequest(BaseModel):
    """JSON v1.0 request envelope for AG-AUD."""

    model_config = ConfigDict(extra="allow")

    contract_version: Literal["1.0"]
    execution_id: str = Field(min_length=1)
    step: int = Field(ge=1)
    iteration: int = Field(ge=1)
    agent_id: Literal["AG-AUD"]
    business_profile_id: str | None = None
    user_request: str | None = None
    input: AuditInput
    sent_at: datetime | None = None

    @field_validator("execution_id")
    @classmethod
    def _execution_id_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("execution_id must not be blank")
        return value


class CheckResult(BaseModel):
    criterio: str
    resultado: Literal["PASSED", "FAILED"]
    evidencia: str


class Hallazgo(BaseModel):
    criterio: str
    detalle: str
    severidad: Literal["alta", "media", "baja"]


class DataSource(BaseModel):
    source: str
    ref: str


class AuditOutput(BaseModel):
    veredicto: Literal["APROBADO", "RECHAZADO"]
    score: int = Field(ge=0, le=100)
    checks: list[CheckResult]
    hallazgos: list[Hallazgo]
    return_to: Literal["AG-EST", "AG-BOR", "AG-COP"] | None
    approval_id: str | None
    content_hash: str | None
    content_signature: str | None


class AuditError(BaseModel):
    code: ErrorCode
    message: str
    retryable: bool = False


class AuditResponse(BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    execution_id: str
    agent_id: Literal["AG-AUD"] = "AG-AUD"
    status: Literal["completed", "rejected", "failed"]
    output: AuditOutput | None = None
    data_sources: list[DataSource] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: AuditError | None = None
    started_at: datetime
    finished_at: datetime


class VerifyRequest(BaseModel):
    """Verification request sent by AG-PUB before publishing to Instagram."""

    model_config = ConfigDict(extra="allow")

    approval_id: str = Field(min_length=1)
    asset_url: str = Field(min_length=1)
    caption: str
    alt_text: str = ""
    content_hash: str | None = None
    content_signature: str | None = None

    @field_validator("alt_text", mode="before")
    @classmethod
    def _none_alt_text_is_empty(cls, value: Any) -> Any:
        return "" if value is None else value


class VerifyResponse(BaseModel):
    """Verification response returned to AG-PUB (always HTTP 200)."""

    valid: bool
    approval_id: str
    execution_id: str | None = None
    expected_content_hash: str
    signature_valid: bool | None = None
    reason: str
    verified_at: datetime
