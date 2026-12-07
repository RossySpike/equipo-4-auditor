"""Persistence layer for AG-AUD: rubrics per profile, approvals, traces, and idempotency.

Supports PostgreSQL (Neon / Supabase Session Pooler) when `DATABASE_URL` is set,
and transparently falls back to a local SQLite database for hermetic tests and
offline development. `/health` never instantiates or queries this module.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from .models import VENEZUELA_TZ, AuditRequest, AuditResponse, now_ve

if TYPE_CHECKING:
    from .config import Settings

DEFAULT_WEIGHTS: dict[str, int] = {
    "Ortografía, Gramática y Claridad": 10,
    "Coherencia Texto–Imagen–Idea": 16,
    "Veracidad de Datos Comercial": 24,
    "Alineación Estratégica y Audiencia": 16,
    "Voz, Tono y Reglas de Marca": 12,
    "Riesgo y Afirmaciones No Sustentadas": 12,
    "Límites Técnicos de Instagram": 10,
}

DEFAULT_SEVERE_CRITERIA: tuple[str, ...] = (
    "Veracidad de Datos Comercial",
    "Riesgo y Afirmaciones No Sustentadas",
    "Límites Técnicos de Instagram",
)

SCHEMA_SQL_PATH = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


@dataclass(frozen=True)
class ProfileRubric:
    """Parameterized audit rubric loaded for a business_profile_id."""

    business_profile_id: str
    approval_threshold: int
    weights: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    severe_criteria: tuple[str, ...] = DEFAULT_SEVERE_CRITERIA
    extra_prohibited_terms: tuple[str, ...] = ()
    from_db: bool = False


@dataclass(frozen=True)
class ApprovalRecord:
    """Persisted approval record verified by AG-PUB via /verify."""

    approval_id: str
    execution_id: str
    iteration: int
    business_profile_id: str | None
    content_hash: str
    content_signature: str
    asset_url: str
    score: int
    revoked: bool
    created_at: str


def compute_input_hash(request: AuditRequest) -> str:
    """Deterministic SHA-256 of the auditable input payload for idempotency."""

    canonical = json.dumps(
        request.input.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class AuditStore(Protocol):
    def get_rubric(self, business_profile_id: str | None) -> ProfileRubric | None: ...
    def upsert_rubric(self, rubric: ProfileRubric) -> None: ...
    def get_idempotent_response(
        self, execution_id: str, iteration: int, input_hash: str
    ) -> AuditResponse | None: ...
    def save_audit_result(
        self, request: AuditRequest, input_hash: str, response: AuditResponse
    ) -> None: ...
    def get_approval(self, approval_id: str) -> ApprovalRecord | None: ...
    def get_traces_by_execution(self, execution_id: str) -> list[dict[str, Any]]: ...


# ---------------------------------------------------------------------------
# SQLite backend (local / CI / hermetic tests)
# ---------------------------------------------------------------------------

_SQLITE_LOCK = threading.Lock()

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS audit_rubrics (
    business_profile_id TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    approval_threshold INTEGER NOT NULL DEFAULT 85,
    weights TEXT NOT NULL,
    severe_criteria TEXT NOT NULL,
    extra_prohibited_terms TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_approvals (
    approval_id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    iteration INTEGER NOT NULL,
    business_profile_id TEXT,
    content_hash TEXT NOT NULL,
    content_signature TEXT NOT NULL,
    asset_url TEXT NOT NULL,
    veredicto TEXT NOT NULL,
    score INTEGER NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id TEXT NOT NULL,
    iteration INTEGER NOT NULL,
    step INTEGER NOT NULL,
    agent_id TEXT NOT NULL DEFAULT 'AG-AUD',
    business_profile_id TEXT,
    user_request TEXT,
    input_hash TEXT NOT NULL,
    input_payload TEXT NOT NULL,
    output_payload TEXT,
    response_envelope TEXT NOT NULL,
    data_sources TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL,
    return_to TEXT,
    approval_id TEXT,
    error TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    UNIQUE (execution_id, iteration, input_hash)
);
"""


class SQLiteAuditStore:
    """Thread-safe SQLite store mirroring the Neon/PostgreSQL schema."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        if not self._initialized:
            conn.executescript(_SQLITE_DDL)
            conn.commit()
            self._initialized = True
        return conn

    def get_rubric(self, business_profile_id: str | None) -> ProfileRubric | None:
        candidates = [business_profile_id, "DEFAULT"] if business_profile_id else ["DEFAULT"]
        with _SQLITE_LOCK:
            with self._connect() as conn:
                for profile_id in candidates:
                    row = conn.execute(
                        "SELECT * FROM audit_rubrics WHERE business_profile_id = ?",
                        (profile_id,),
                    ).fetchone()
                    if row is not None:
                        return ProfileRubric(
                            business_profile_id=row["business_profile_id"],
                            approval_threshold=int(row["approval_threshold"]),
                            weights=json.loads(row["weights"]),
                            severe_criteria=tuple(json.loads(row["severe_criteria"])),
                            extra_prohibited_terms=tuple(
                                json.loads(row["extra_prohibited_terms"])
                            ),
                            from_db=True,
                        )
        return None

    def upsert_rubric(self, rubric: ProfileRubric) -> None:
        with _SQLITE_LOCK:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO audit_rubrics (
                        business_profile_id, description, approval_threshold,
                        weights, severe_criteria, extra_prohibited_terms, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(business_profile_id) DO UPDATE SET
                        approval_threshold = excluded.approval_threshold,
                        weights = excluded.weights,
                        severe_criteria = excluded.severe_criteria,
                        extra_prohibited_terms = excluded.extra_prohibited_terms,
                        updated_at = excluded.updated_at
                    """,
                    (
                        rubric.business_profile_id,
                        "",
                        rubric.approval_threshold,
                        json.dumps(rubric.weights, ensure_ascii=False),
                        json.dumps(list(rubric.severe_criteria), ensure_ascii=False),
                        json.dumps(list(rubric.extra_prohibited_terms), ensure_ascii=False),
                        now_ve().isoformat(),
                    ),
                )
                conn.commit()

    def get_idempotent_response(
        self, execution_id: str, iteration: int, input_hash: str
    ) -> AuditResponse | None:
        with _SQLITE_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT response_envelope
                    FROM audit_traces
                    WHERE execution_id = ? AND iteration = ? AND input_hash = ?
                      AND status IN ('completed', 'rejected')
                    LIMIT 1
                    """,
                    (execution_id, iteration, input_hash),
                ).fetchone()
                if row is None:
                    return None
                return AuditResponse.model_validate_json(row["response_envelope"])

    def save_audit_result(
        self, request: AuditRequest, input_hash: str, response: AuditResponse
    ) -> None:
        output_dict = response.output.model_dump(mode="json") if response.output else None
        approval_id = output_dict.get("approval_id") if output_dict else None
        return_to = output_dict.get("return_to") if output_dict else None

        with _SQLITE_LOCK:
            with self._connect() as conn:
                if (
                    response.status == "completed"
                    and response.output is not None
                    and response.output.approval_id
                    and response.output.content_hash
                ):
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO audit_approvals (
                            approval_id, execution_id, iteration, business_profile_id,
                            content_hash, content_signature, asset_url,
                            veredicto, score, revoked, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            response.output.approval_id,
                            response.execution_id,
                            request.iteration,
                            request.business_profile_id,
                            response.output.content_hash,
                            response.output.content_signature or "",
                            request.input.borrador.asset_url,
                            response.output.veredicto,
                            response.output.score,
                            response.finished_at.isoformat(),
                        ),
                    )

                if response.status != "failed":
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO audit_traces (
                            execution_id, iteration, step, agent_id, business_profile_id,
                            user_request, input_hash, input_payload, output_payload,
                            response_envelope, data_sources, status, return_to,
                            approval_id, error, started_at, finished_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            response.execution_id,
                            request.iteration,
                            request.step,
                            request.agent_id,
                            request.business_profile_id,
                            request.user_request,
                            input_hash,
                            json.dumps(
                                request.model_dump(mode="json", by_alias=True),
                                ensure_ascii=False,
                            ),
                            json.dumps(output_dict, ensure_ascii=False)
                            if output_dict is not None
                            else None,
                            json.dumps(response.model_dump(mode="json"), ensure_ascii=False),
                            json.dumps(
                                [s.model_dump() for s in response.data_sources],
                                ensure_ascii=False,
                            ),
                            response.status,
                            return_to,
                            approval_id,
                            json.dumps(response.error.model_dump(), ensure_ascii=False)
                            if response.error
                            else None,
                            response.started_at.isoformat(),
                            response.finished_at.isoformat(),
                        ),
                    )
                conn.commit()

    def get_approval(self, approval_id: str) -> ApprovalRecord | None:
        with _SQLITE_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM audit_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                if row is None:
                    return None
                return ApprovalRecord(
                    approval_id=row["approval_id"],
                    execution_id=row["execution_id"],
                    iteration=int(row["iteration"]),
                    business_profile_id=row["business_profile_id"],
                    content_hash=row["content_hash"],
                    content_signature=row["content_signature"],
                    asset_url=row["asset_url"],
                    score=int(row["score"]),
                    revoked=bool(row["revoked"]),
                    created_at=row["created_at"],
                )

    def get_traces_by_execution(self, execution_id: str) -> list[dict[str, Any]]:
        with _SQLITE_LOCK:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT execution_id, iteration, step, agent_id, business_profile_id,
                           status, return_to, approval_id, data_sources, started_at, finished_at
                    FROM audit_traces
                    WHERE execution_id = ?
                    ORDER BY iteration ASC, id ASC
                    """,
                    (execution_id,),
                ).fetchall()
                return [
                    {
                        "execution_id": row["execution_id"],
                        "iteration": row["iteration"],
                        "step": row["step"],
                        "agent_id": row["agent_id"],
                        "business_profile_id": row["business_profile_id"],
                        "status": row["status"],
                        "return_to": row["return_to"],
                        "approval_id": row["approval_id"],
                        "data_sources": json.loads(row["data_sources"]),
                        "started_at": row["started_at"],
                        "finished_at": row["finished_at"],
                    }
                    for row in rows
                ]


# ---------------------------------------------------------------------------
# PostgreSQL backend (Neon / Supabase Session Pooler)
# ---------------------------------------------------------------------------


class PostgresAuditStore:
    """Lazy PostgreSQL store (Neon/Supabase) using psycopg v3."""

    def __init__(self, dsn: str, auto_init: bool = True) -> None:
        self._dsn = dsn
        self._auto_init = auto_init
        self._schema_ready = False
        self._lock = threading.Lock()

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(self._dsn, row_factory=dict_row)
        if self._auto_init and not self._schema_ready:
            with self._lock:
                if not self._schema_ready:
                    schema_sql = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
                    with conn.cursor() as cur:
                        cur.execute(schema_sql)
                    conn.commit()
                    self._schema_ready = True
        return conn

    def get_rubric(self, business_profile_id: str | None) -> ProfileRubric | None:
        candidates = [business_profile_id, "DEFAULT"] if business_profile_id else ["DEFAULT"]
        with self._connect() as conn:
            with conn.cursor() as cur:
                for profile_id in candidates:
                    cur.execute(
                        "SELECT * FROM audit_rubrics WHERE business_profile_id = %s",
                        (profile_id,),
                    )
                    row = cur.fetchone()
                    if row is not None:
                        return ProfileRubric(
                            business_profile_id=row["business_profile_id"],
                            approval_threshold=int(row["approval_threshold"]),
                            weights=dict(row["weights"]),
                            severe_criteria=tuple(row["severe_criteria"]),
                            extra_prohibited_terms=tuple(row["extra_prohibited_terms"]),
                            from_db=True,
                        )
        return None

    def upsert_rubric(self, rubric: ProfileRubric) -> None:
        from psycopg.types.json import Jsonb

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_rubrics (
                        business_profile_id, description, approval_threshold,
                        weights, severe_criteria, extra_prohibited_terms, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (business_profile_id) DO UPDATE SET
                        approval_threshold = EXCLUDED.approval_threshold,
                        weights = EXCLUDED.weights,
                        severe_criteria = EXCLUDED.severe_criteria,
                        extra_prohibited_terms = EXCLUDED.extra_prohibited_terms,
                        updated_at = NOW()
                    """,
                    (
                        rubric.business_profile_id,
                        "",
                        rubric.approval_threshold,
                        Jsonb(rubric.weights),
                        Jsonb(list(rubric.severe_criteria)),
                        Jsonb(list(rubric.extra_prohibited_terms)),
                    ),
                )
            conn.commit()

    def get_idempotent_response(
        self, execution_id: str, iteration: int, input_hash: str
    ) -> AuditResponse | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT response_envelope
                    FROM audit_traces
                    WHERE execution_id = %s AND iteration = %s AND input_hash = %s
                      AND status IN ('completed', 'rejected')
                    LIMIT 1
                    """,
                    (execution_id, iteration, input_hash),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return AuditResponse.model_validate(row["response_envelope"])

    def save_audit_result(
        self, request: AuditRequest, input_hash: str, response: AuditResponse
    ) -> None:
        from psycopg.types.json import Jsonb

        output_dict = response.output.model_dump(mode="json") if response.output else None
        approval_id = output_dict.get("approval_id") if output_dict else None
        return_to = output_dict.get("return_to") if output_dict else None

        with self._connect() as conn:
            with conn.cursor() as cur:
                if (
                    response.status == "completed"
                    and response.output is not None
                    and response.output.approval_id
                    and response.output.content_hash
                ):
                    cur.execute(
                        """
                        INSERT INTO audit_approvals (
                            approval_id, execution_id, iteration, business_profile_id,
                            content_hash, content_signature, asset_url,
                            veredicto, score, revoked, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE, %s)
                        ON CONFLICT (approval_id) DO NOTHING
                        """,
                        (
                            response.output.approval_id,
                            response.execution_id,
                            request.iteration,
                            request.business_profile_id,
                            response.output.content_hash,
                            response.output.content_signature or "",
                            request.input.borrador.asset_url,
                            response.output.veredicto,
                            response.output.score,
                            response.finished_at,
                        ),
                    )

                if response.status != "failed":
                    cur.execute(
                        """
                        INSERT INTO audit_traces (
                            execution_id, iteration, step, agent_id, business_profile_id,
                            user_request, input_hash, input_payload, output_payload,
                            response_envelope, data_sources, status, return_to,
                            approval_id, error, started_at, finished_at
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (execution_id, iteration, input_hash) DO NOTHING
                        """,
                        (
                            response.execution_id,
                            request.iteration,
                            request.step,
                            request.agent_id,
                            request.business_profile_id,
                            request.user_request,
                            input_hash,
                            Jsonb(request.model_dump(mode="json", by_alias=True)),
                            Jsonb(output_dict) if output_dict is not None else None,
                            Jsonb(response.model_dump(mode="json")),
                            Jsonb([s.model_dump() for s in response.data_sources]),
                            response.status,
                            return_to,
                            approval_id,
                            Jsonb(response.error.model_dump()) if response.error else None,
                            response.started_at,
                            response.finished_at,
                        ),
                    )
            conn.commit()

    def get_approval(self, approval_id: str) -> ApprovalRecord | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM audit_approvals WHERE approval_id = %s",
                    (approval_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return ApprovalRecord(
                    approval_id=row["approval_id"],
                    execution_id=row["execution_id"],
                    iteration=int(row["iteration"]),
                    business_profile_id=row["business_profile_id"],
                    content_hash=row["content_hash"],
                    content_signature=row["content_signature"],
                    asset_url=row["asset_url"],
                    score=int(row["score"]),
                    revoked=bool(row["revoked"]),
                    created_at=row["created_at"].astimezone(VENEZUELA_TZ).isoformat(),
                )

    def get_traces_by_execution(self, execution_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT execution_id, iteration, step, agent_id, business_profile_id,
                           status, return_to, approval_id, data_sources, started_at, finished_at
                    FROM audit_traces
                    WHERE execution_id = %s
                    ORDER BY iteration ASC, id ASC
                    """,
                    (execution_id,),
                )
                rows = cur.fetchall()
                return [
                    {
                        "execution_id": row["execution_id"],
                        "iteration": row["iteration"],
                        "step": row["step"],
                        "agent_id": row["agent_id"],
                        "business_profile_id": row["business_profile_id"],
                        "status": row["status"],
                        "return_to": row["return_to"],
                        "approval_id": row["approval_id"],
                        "data_sources": list(row["data_sources"]),
                        "started_at": row["started_at"].astimezone(VENEZUELA_TZ).isoformat(),
                        "finished_at": row["finished_at"].astimezone(VENEZUELA_TZ).isoformat(),
                    }
                    for row in rows
                ]


def build_audit_store(settings: Settings) -> AuditStore:
    """Create the configured persistence store (Neon/Postgres or local SQLite)."""

    if settings.database_url is not None:
        return PostgresAuditStore(
            dsn=settings.database_url.get_secret_value(),
            auto_init=settings.db_auto_init,
        )
    return SQLiteAuditStore(db_path=settings.resolved_sqlite_path)
