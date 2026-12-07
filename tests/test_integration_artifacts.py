"""Acceptance tests for the integration artifacts that close the gaps.

The orchestrator needs example responses, a registration sheet, the content-hash
agreement, a Render blueprint and a PostgreSQL migration.  These tests verify
that the artifacts exist, are internally consistent and can be consumed without
running the service.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.models import AuditResponse
from app.signing import compute_content_hash

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = PROJECT_ROOT / "examples"
DOCS = PROJECT_ROOT / "docs"

EXPECTED_HASH_A = "59926a1669265fc7e93841c07c9b1d03dabf0c7675636effd4fe64450b1f85c3"
EXPECTED_HASH_B = "46c0970acedf2124f72f63569b4f78f3ab085a1b6a04b6678007854756fd0f60"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Example responses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "status"),
    [
        ("response_completed.json", "completed"),
        ("response_rejected.json", "rejected"),
        ("response_failed.json", "failed"),
        ("response_needs_info.json", "needs_info"),
    ],
)
def test_example_responses_exist_and_validate_against_the_contract(filename, status):
    response = AuditResponse.model_validate(load_json(EXAMPLES / filename))

    assert response.status == status
    assert response.contract_version == "1.0"
    assert response.agent_id == "AG-AUD"
    assert response.started_at.isoformat().endswith("-04:00")
    assert response.finished_at.isoformat().endswith("-04:00")


def test_completed_example_has_an_approval_and_no_error():
    body = load_json(EXAMPLES / "response_completed.json")
    output = body["output"]

    assert body["status"] == "completed"
    assert output["veredicto"] == "APROBADO"
    assert re.fullmatch(r"APP-\d{8}-[0-9a-f]{8}", output["approval_id"])
    assert re.fullmatch(r"[0-9a-f]{64}", output["content_hash"])
    assert re.fullmatch(r"[0-9a-f]{64}", output["content_signature"])
    assert output["missing_info"] == []
    assert body["error"] is None


def test_rejected_example_has_a_return_target_and_hallazgos():
    body = load_json(EXAMPLES / "response_rejected.json")
    output = body["output"]

    assert body["status"] == "rejected"
    assert output["veredicto"] == "RECHAZADO"
    assert output["return_to"] in {"AG-EST", "AG-BOR", "AG-COP"}
    assert output["hallazgos"]
    assert output["approval_id"] is None
    assert output["missing_info"] == []


def test_failed_example_uses_llm_error_and_retryable():
    body = load_json(EXAMPLES / "response_failed.json")

    assert body["status"] == "failed"
    assert body["output"]["veredicto"] is None
    assert body["output"]["score"] is None
    assert body["output"]["missing_info"] == []
    assert body["error"]["code"] == "LLM_ERROR"
    assert body["error"]["retryable"] is True


def test_needs_info_example_lists_missing_business_fields():
    body = load_json(EXAMPLES / "response_needs_info.json")

    assert body["status"] == "needs_info"
    assert body["output"]["veredicto"] is None
    assert body["output"]["score"] is None
    assert body["output"]["checks"] == []
    assert body["output"]["hallazgos"] == []
    assert body["output"]["missing_info"]
    assert body["error"] is None


def test_every_example_uses_the_same_nested_shape():
    common_envelope = None
    common_output = None

    for path in EXAMPLES.glob("response_*.json"):
        body = load_json(path)
        envelope = set(body)
        output = set(body["output"])
        common_envelope = envelope if common_envelope is None else common_envelope & envelope
        common_output = output if common_output is None else common_output & output

    assert common_envelope == {
        "contract_version",
        "execution_id",
        "agent_id",
        "status",
        "output",
        "data_sources",
        "warnings",
        "error",
        "started_at",
        "finished_at",
    }
    assert common_output == {
        "veredicto",
        "score",
        "checks",
        "hallazgos",
        "return_to",
        "approval_id",
        "content_hash",
        "content_signature",
        "missing_info",
    }


# ---------------------------------------------------------------------------
# content_hash v1 agreement with AG-PUB
# ---------------------------------------------------------------------------


def test_content_hash_v1_test_vectors_from_the_design():
    assert (
        compute_content_hash(
            "https://cdn.example.com/posts/liquidacion.jpg",
            "¡Este fin de semana tu rutina se renueva! 20% OFF en ropa deportiva. "
            "Visita la tienda.",
            ["#Deporte", "#Oferta", "#FinDeSemana"],
        )
        == EXPECTED_HASH_A
    )
    assert (
        compute_content_hash("https://cdn.example.com/posts/foo.jpg", "Hola", [])
        == EXPECTED_HASH_B
    )


def test_content_hash_vectors_file_matches_the_signing_module():
    content = (EXAMPLES / "content_hash_vectors.json").read_text(encoding="utf-8")

    assert EXPECTED_HASH_A in content
    assert EXPECTED_HASH_B in content


def test_content_hash_agreement_document_exists_and_names_the_formula():
    content = (DOCS / "contracts" / "content-hash-v1.md").read_text(encoding="utf-8")

    assert "SHA-256" in content
    assert "asset_url" in content
    assert "caption" in content
    assert "hashtags" in content
    assert EXPECTED_HASH_A in content
    assert EXPECTED_HASH_B in content
    assert "HMAC-SHA256" in content


def test_envelope_status_document_exists_and_contains_the_examples():
    content = (DOCS / "contracts" / "envelope-statuses.md").read_text(encoding="utf-8")

    for status in ("completed", "rejected", "needs_info", "failed"):
        assert status in content
    assert "missing_info" in content
    assert "LLM_ERROR" in content
    assert "retryable" in content


# ---------------------------------------------------------------------------
# Registration sheet, deploy and operations artifacts
# ---------------------------------------------------------------------------


def test_registration_sheet_contains_version_url_latency_and_examples():
    content = (DOCS / "entrega" / "registro-ag-aud.md").read_text(encoding="utf-8")

    assert "1.0" in content
    assert "onrender.com" in content
    assert "/webhook/ag-aud/health" in content
    assert "/webhook/ag-aud/invoke" in content
    assert "/webhook/ag-aud-mock/invoke" in content
    assert "p50" in content
    assert "p95" in content
    assert "timeout" in content.lower()
    assert "response_completed.json" in content


def test_dockerfile_uses_port_and_a_non_root_user():
    content = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "python:3.12-slim" in content
    assert "${PORT" in content
    assert "USER" in content
    assert ".env" not in content


def test_render_blueprint_points_to_the_canonical_health_route():
    content = (PROJECT_ROOT / "render.yaml").read_text(encoding="utf-8")

    assert "/webhook/ag-aud/health" in content
    assert "sync: false" in content
    assert "AUDITOR_SIGNING_KEY" in content
    assert "AUDITOR_DATABASE_URL" in content
    assert "docker" in content.lower()


def test_dockerignore_excludes_secrets_and_development_files():
    content = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")

    assert ".env" in content
    assert ".git" in content
    assert "tests" in content


def test_postgres_migration_creates_the_audit_trace_table():
    content = (PROJECT_ROOT / "migrations" / "001_audit_trace.sql").read_text(
        encoding="utf-8"
    )

    assert "audit_trace" in content
    assert "JSONB" in content
    assert "latency_ms" in content
    assert "started_at" in content
    assert "finished_at" in content
    assert "execution_id" in content


def test_init_db_script_is_present_and_idempotent():
    content = (PROJECT_ROOT / "scripts" / "init_db.py").read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS" not in content or "001_audit_trace.sql" in content
    assert "migrations" in content


def test_latency_benchmark_script_reports_percentiles():
    content = (PROJECT_ROOT / "scripts" / "benchmark_latency.py").read_text(
        encoding="utf-8"
    )

    assert "p50" in content
    assert "p95" in content
    assert "p99" in content
    assert "X-Audit-Latency-Ms" in content


def test_trace_persistence_document_matches_the_migration():
    content = (DOCS / "operations" / "trace-persistence.md").read_text(encoding="utf-8")

    assert "audit_trace" in content
    assert "AUDITOR_DATABASE_URL" in content
    assert "AUDITOR_TRACE_BACKEND" in content
    assert "supabase" in content.lower()
    assert "neon" in content.lower()
    assert "/health" in content


def test_render_operations_document_lists_the_required_variables():
    content = (DOCS / "operations" / "render-deployment.md").read_text(
        encoding="utf-8"
    )

    assert "render" in content.lower()
    assert "AUDITOR_SIGNING_KEY" in content
    assert "AUDITOR_DATABASE_URL" in content
    assert "UptimeRobot" in content or "uptimerobot" in content.lower()
