"""Pydantic models for the AG-AUD JSON v1.0 contract."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Brief(BaseModel):
    """Strategic brief produced by AG-EST."""

    model_config = ConfigDict(extra="allow")

    idea_id: str | None = None
    objetivo: str = ""
    audiencia: str = ""


class Borrador(BaseModel):
    """Visual draft produced by AG-BOR."""

    model_config = ConfigDict(extra="allow")

    asset_url: str = Field(min_length=1)
    alt_text: str = ""
    concepto_visual: str | None = None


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

    empresa: str | None = None
    promociones: list[str | dict[str, Any]] = Field(default_factory=list)
    facts: list[str | dict[str, Any]] = Field(default_factory=list)
    reglas_marca: dict[str, Any] | list[Any] | str | None = None
    palabras_prohibidas: list[str] = Field(default_factory=list)
    tono: str | None = None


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
    veredicto: Literal["APROBADO", "RECHAZADO"] | None = None
    score: int | None = Field(default=None, ge=0, le=100)
    checks: list[CheckResult] = Field(default_factory=list)
    hallazgos: list[Hallazgo] = Field(default_factory=list)
    return_to: Literal["AG-EST", "AG-BOR", "AG-COP"] | None = None
    approval_id: str | None = None
    content_hash: str | None = None
    content_signature: str | None = None
    missing_info: list[str] = Field(default_factory=list)


class AuditError(BaseModel):
    code: str
    message: str
    retryable: bool = False


class AuditResponse(BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    execution_id: str
    agent_id: Literal["AG-AUD"] = "AG-AUD"
    status: Literal["completed", "needs_info", "rejected", "failed"]
    output: AuditOutput
    data_sources: list[DataSource] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: AuditError | None = None
    started_at: datetime
    finished_at: datetime

    @model_validator(mode="after")
    def _status_matches_output(self) -> "AuditResponse":
        """Keep status, decision fields, missing_info and error coherent."""

        output = self.output
        if self.status == "completed":
            if output.veredicto != "APROBADO":
                raise ValueError("completed requires veredicto APROBADO")
            if output.score is None:
                raise ValueError("completed requires a score")
            if output.missing_info:
                raise ValueError("completed cannot report missing_info")
            if self.error is not None:
                raise ValueError("completed cannot carry an error")
        elif self.status == "rejected":
            if output.veredicto != "RECHAZADO":
                raise ValueError("rejected requires veredicto RECHAZADO")
            if output.score is None:
                raise ValueError("rejected requires a score")
            if output.missing_info:
                raise ValueError("rejected cannot report missing_info")
            if self.error is not None:
                raise ValueError("rejected cannot carry an error")
        elif self.status == "needs_info":
            if output.veredicto is not None or output.score is not None:
                raise ValueError("needs_info cannot carry a decision")
            if not output.missing_info:
                raise ValueError("needs_info requires missing_info")
            if self.error is not None:
                raise ValueError("needs_info cannot carry an error")
        else:  # failed
            if output.veredicto is not None or output.score is not None:
                raise ValueError("failed cannot carry a decision")
            if output.missing_info:
                raise ValueError("failed cannot report missing_info")
            if self.error is None:
                raise ValueError("failed requires an error")
        return self
