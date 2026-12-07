"""Best-effort audit trace persistence.

The trace never decides the HTTP response.  Stores report failures through
:class:`TraceResult` and the invoke route logs them without exposing
credentials, DSNs, prompts or payloads.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .config import Settings

logger = logging.getLogger(__name__)

_WRITE_LOCK = threading.Lock()

TRACE_COLUMNS = (
    "execution_id",
    "iteration",
    "step",
    "agent_id",
    "contract_version",
    "status",
    "input_payload",
    "output_payload",
    "data_sources",
    "warnings",
    "error",
    "started_at",
    "finished_at",
    "latency_ms",
)


@dataclass(frozen=True)
class TraceResult:
    """Outcome of a best-effort trace write."""

    written: bool
    errors: list[str] = field(default_factory=list)


class TraceStore(Protocol):
    def append(self, record: dict[str, Any]) -> None: ...


def _write_jsonl(trace_path: Path, record: dict[str, Any]) -> None:
    line = json.dumps(record, ensure_ascii=False, default=str)
    with _WRITE_LOCK:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with trace_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()


class JsonlTraceStore:
    """Append-only local JSONL backup."""

    def __init__(self, trace_path: Path) -> None:
        self.trace_path = trace_path

    def append(self, record: dict[str, Any]) -> None:
        _write_jsonl(self.trace_path, record)


class PostgresTraceStore:
    """Lazy PostgreSQL store using ``psycopg`` v3 and a bounded pool.

    The pool is created on the first append, never at import time and never
    from ``/health``.  Errors are sanitized so a DSN or credential can never
    reach logs or responses.
    """

    def __init__(self, database_url: str, statement_timeout_ms: int = 2000) -> None:
        self._database_url = database_url
        self._statement_timeout_ms = statement_timeout_ms
        self._pool: Any | None = None
        self._lock = threading.Lock()

    def _get_pool(self) -> Any:
        if self._pool is not None:
            return self._pool
        with self._lock:
            if self._pool is None:
                from psycopg_pool import ConnectionPool  # imported lazily

                self._pool = ConnectionPool(
                    conninfo=self._database_url,
                    min_size=0,
                    max_size=5,
                    timeout=2,
                    kwargs={
                        "connect_timeout": 2,
                        "options": (
                            f"-c statement_timeout={self._statement_timeout_ms}"
                        ),
                    },
                    open=True,
                )
        return self._pool

    def append(self, record: dict[str, Any]) -> None:
        try:
            pool = self._get_pool()
            with pool.connection(timeout=2) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO audit_trace (
                            execution_id, iteration, step, agent_id,
                            contract_version, status, input_payload,
                            output_payload, data_sources, warnings, error,
                            started_at, finished_at, latency_ms
                        ) VALUES (
                            %(execution_id)s, %(iteration)s, %(step)s,
                            %(agent_id)s, %(contract_version)s, %(status)s,
                            %(input_payload)s, %(output_payload)s,
                            %(data_sources)s, %(warnings)s, %(error)s,
                            %(started_at)s, %(finished_at)s, %(latency_ms)s
                        )
                        """,
                        {
                            **record,
                            "input_payload": json.dumps(
                                record.get("input_payload"), ensure_ascii=False
                            ),
                            "output_payload": json.dumps(
                                record.get("output_payload"), ensure_ascii=False
                            ),
                            "data_sources": json.dumps(
                                record.get("data_sources", []), ensure_ascii=False
                            ),
                            "warnings": json.dumps(
                                record.get("warnings", []), ensure_ascii=False
                            ),
                            "error": (
                                json.dumps(record["error"], ensure_ascii=False)
                                if record.get("error") is not None
                                else None
                            ),
                        },
                    )
                connection.commit()
        except Exception:  # noqa: BLE001 - sanitized on purpose
            raise RuntimeError("postgres trace write failed") from None


class CompositeTraceStore:
    """Write to every backend; succeed when at least one backend works."""

    def __init__(self, stores: list[TraceStore]) -> None:
        self._stores = stores

    def append(self, record: dict[str, Any]) -> TraceResult:
        errors: list[str] = []
        written = False
        for store in self._stores:
            try:
                store.append(record)
            except Exception as exc:  # noqa: BLE001 - best effort
                errors.append(f"{type(store).__name__}: {type(exc).__name__}")
                logger.warning(
                    "Trace backend failed: %s", type(store).__name__
                )
                continue
            written = True
        return TraceResult(written=written, errors=errors)


def build_trace_store(settings: Settings) -> TraceStore:
    """Build the configured store without opening any connection."""

    stores: list[TraceStore] = []
    if settings.trace_backend in {"jsonl", "both"}:
        stores.append(JsonlTraceStore(settings.trace_path))
    if settings.trace_backend in {"postgres", "both"} and settings.database_url:
        stores.append(
            PostgresTraceStore(
                settings.database_url,
                statement_timeout_ms=settings.db_statement_timeout_ms,
            )
        )
    return CompositeTraceStore(stores)


def append_trace(trace_path: Path, record: dict[str, Any]) -> None:
    """Append one JSON line, creating the parent directory when needed.

    Kept as a public helper for callers that only need the local backend.
    """

    _write_jsonl(trace_path, record)
