"""Tests for JSON Schema v1.0 validation, exact webhook routes, -04:00 dates, and HTTP 200."""

from __future__ import annotations

from app.gemini import SYSTEM_PROMPT
from app.main import app
from app.schema_validator import validate_request_schema, validate_response_schema


def test_webhook_health_route(client):
    response = client.get("/webhook/ag-aud/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "agent_id": "AG-AUD", "version": "1.0.0"}


def test_webhook_invoke_route_matches_response_schema_and_ve_timezone(client, payload):
    assert validate_request_schema(payload) == []

    response = client.post("/webhook/ag-aud/invoke", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert validate_response_schema(body) == []
    assert body["status"] == "completed"
    assert body["started_at"].endswith("-04:00")
    assert body["finished_at"].endswith("-04:00")


def test_webhook_invoke_invalid_payload_returns_http_200_failed_envelope(client, payload):
    del payload["input"]["copy"]["caption"]

    response = client.post("/webhook/ag-aud/invoke", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert validate_response_schema(body) == []
    assert body["status"] == "failed"
    assert body["execution_id"] == payload["execution_id"]
    assert body["output"] is None
    assert body["error"]["code"] == "INVALID_INPUT"
    assert body["error"]["retryable"] is False


def test_webhook_invoke_invalid_json_returns_http_200_failed_envelope(client):
    response = client.post(
        "/webhook/ag-aud/invoke",
        content="{broken json",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 200
    body = response.json()
    assert validate_response_schema(body) == []
    assert body["status"] == "failed"
    assert body["execution_id"] == "UNKNOWN"
    assert body["error"]["code"] == "INVALID_INPUT"
    assert body["error"]["retryable"] is False


def test_code_and_prompts_have_no_fixed_retail_industry_references():
    assert "retail" not in app.description.lower()
    assert "retail" not in SYSTEM_PROMPT.lower()


def test_orchestrator_step5_example_request_passes_schema_and_approves(client):
    import json
    from pathlib import Path

    sample = json.loads(
        Path("examples/request_ag_aud_step5.json").read_text(encoding="utf-8")
    )
    assert sample["step"] == 5
    assert validate_request_schema(sample) == []

    response = client.post("/webhook/ag-aud/invoke", json=sample)
    body = response.json()
    assert response.status_code == 200
    assert validate_response_schema(body) == []
    assert body["status"] == "completed"
    assert body["output"]["veredicto"] == "APROBADO"
    assert body["output"]["score"] == 100
