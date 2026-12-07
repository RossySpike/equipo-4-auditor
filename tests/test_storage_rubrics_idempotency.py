"""Tests for persistence (SQLite/Postgres store), profile rubrics, traces, and idempotency."""

from __future__ import annotations

from pathlib import Path

from app.config import PROJECT_ROOT, Settings
from app.storage import (
    DEFAULT_SEVERE_CRITERIA,
    DEFAULT_WEIGHTS,
    PostgresAuditStore,
    ProfileRubric,
    SQLiteAuditStore,
    build_audit_store,
)


def test_idempotency_returns_same_approval_id_without_duplicating_db_rows(client, payload, trace_path):
    first = client.post("/webhook/ag-aud/invoke", json=payload).json()
    second = client.post("/webhook/ag-aud/invoke", json=payload).json()

    assert first["status"] == "completed"
    assert second["status"] == "completed"
    assert first["output"]["approval_id"] == second["output"]["approval_id"]
    assert first["output"]["content_hash"] == second["output"]["content_hash"]
    assert first["started_at"] == second["started_at"]

    store = SQLiteAuditStore(Path(trace_path).with_suffix(".db"))
    traces = store.get_traces_by_execution(payload["execution_id"])
    assert len(traces) == 1
    assert traces[0]["approval_id"] == first["output"]["approval_id"]


def test_idempotency_allows_new_iteration_for_same_execution(client, payload, trace_path):
    payload["input"]["copy"]["caption"] = "La nueva colección ya está aquí."
    first = client.post("/webhook/ag-aud/invoke", json=payload).json()
    assert first["status"] == "rejected"

    payload["iteration"] = 2
    payload["input"]["copy"]["caption"] = (
        "¡Este fin de semana tu rutina se renueva! 20% OFF en ropa deportiva. Visita la tienda."
    )
    second = client.post("/webhook/ag-aud/invoke", json=payload).json()
    assert second["status"] == "completed"

    store = SQLiteAuditStore(Path(trace_path).with_suffix(".db"))
    traces = store.get_traces_by_execution(payload["execution_id"])
    assert len(traces) == 2
    assert [t["iteration"] for t in traces] == [1, 2]
    assert [t["status"] for t in traces] == ["rejected", "completed"]


def test_profile_rubric_in_db_overrides_threshold_and_prohibited_terms(client, payload, trace_path):
    db_path = Path(trace_path).with_suffix(".db")
    store = SQLiteAuditStore(db_path)
    store.upsert_rubric(
        ProfileRubric(
            business_profile_id="BP-STRICT",
            approval_threshold=95,
            weights=dict(DEFAULT_WEIGHTS),
            severe_criteria=DEFAULT_SEVERE_CRITERIA,
            extra_prohibited_terms=("rutina",),
        )
    )

    payload["business_profile_id"] = "BP-STRICT"
    response = client.post("/webhook/ag-aud/invoke", json=payload)
    body = response.json()

    assert response.status_code == 200
    assert body["status"] == "rejected"
    assert body["output"]["veredicto"] == "RECHAZADO"
    assert {"source": "auditor.rubrica", "ref": "BP-STRICT"} in body["data_sources"]
    assert any("rutina" in h["detalle"].lower() for h in body["output"]["hallazgos"])


def test_default_rubric_fallback_used_when_profile_not_registered(client, payload, trace_path):
    db_path = Path(trace_path).with_suffix(".db")
    store = SQLiteAuditStore(db_path)
    store.upsert_rubric(
        ProfileRubric(
            business_profile_id="DEFAULT",
            approval_threshold=95,
            weights=dict(DEFAULT_WEIGHTS),
            severe_criteria=DEFAULT_SEVERE_CRITERIA,
            extra_prohibited_terms=(),
        )
    )

    # Spelling error drops score to 90, which fails DEFAULT threshold 95.
    payload["business_profile_id"] = "BP-UNKNOWN-INDUSTRY"
    payload["input"]["copy"]["caption"] = (
        "¡Este fin de semana  tu rutina se renueva! 20% OFF en ropa deportiva. Visita la tienda."
    )
    body = client.post("/webhook/ag-aud/invoke", json=payload).json()

    assert body["output"]["score"] == 90
    assert body["output"]["veredicto"] == "RECHAZADO"
    assert {"source": "auditor.rubrica", "ref": "DEFAULT"} in body["data_sources"]


def test_approval_is_persisted_in_db_and_verified_by_ag_pub(client, payload, trace_path):
    out = client.post("/webhook/ag-aud/invoke", json=payload).json()["output"]
    store = SQLiteAuditStore(Path(trace_path).with_suffix(".db"))
    approval = store.get_approval(out["approval_id"])

    assert approval is not None
    assert approval.content_hash == out["content_hash"]
    assert approval.execution_id == payload["execution_id"]
    assert approval.revoked is False


def test_build_audit_store_selects_postgres_lazily_when_database_url_set(tmp_path):
    settings = Settings(
        _env_file=None,
        database_url="postgresql://user:pass@ep-demo.us-east-2.aws.neon.tech/neondb?sslmode=require",
        trace_path=tmp_path / "trace.jsonl",
    )
    store = build_audit_store(settings)
    assert isinstance(store, PostgresAuditStore)


def test_sql_scripts_exist_and_contain_no_hardcoded_retail_data():
    for filename in ("schema.sql", "seed.sql", "queries.sql"):
        path = PROJECT_ROOT / "db" / filename
        assert path.is_file(), f"Missing {path}"
        content = path.read_text(encoding="utf-8")
        assert content.strip()
        assert "retailventure" not in content.lower()
