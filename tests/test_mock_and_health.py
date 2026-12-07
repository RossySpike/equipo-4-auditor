"""Tests for /webhook/ag-aud-mock/invoke scenarios and DB-free /health endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.schema_validator import validate_response_schema


@pytest.mark.parametrize("route", ["/health", "/webhook/ag-aud/health", "/webhook/ag-aud-mock/health"])
def test_health_endpoints_never_touch_database_or_trace(client, trace_path, monkeypatch, route):
    def forbid_db(_settings):
        raise AssertionError("Health endpoints must NEVER instantiate or query the database")

    monkeypatch.setattr("app.main.build_audit_store", forbid_db)

    response = client.get(route)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["agent_id"] == "AG-AUD"
    assert not Path(trace_path).exists()
    assert not Path(trace_path).with_suffix(".db").exists()


def test_mock_default_scenario_returns_valid_approved_envelope(client, payload, trace_path):
    response = client.post("/webhook/ag-aud-mock/invoke", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert validate_response_schema(body) == []
    assert body["status"] == "completed"
    assert body["output"]["veredicto"] == "APROBADO"
    assert body["output"]["approval_id"]
    assert body["output"]["content_hash"]
    assert body["started_at"].endswith("-04:00")
    assert not Path(trace_path).exists()
    assert not Path(trace_path).with_suffix(".db").exists()


@pytest.mark.parametrize(
    ("scenario", "expected_return_to"),
    [
        ("rejected", "AG-COP"),
        ("rejected_cop", "AG-COP"),
        ("rejected_bor", "AG-BOR"),
        ("rejected_est", "AG-EST"),
    ],
)
def test_mock_rejection_scenarios(client, payload, scenario, expected_return_to):
    payload["mock_scenario"] = scenario

    response = client.post("/webhook/ag-aud-mock/invoke", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert validate_response_schema(body) == []
    assert body["status"] == "rejected"
    assert body["output"]["veredicto"] == "RECHAZADO"
    assert body["output"]["return_to"] == expected_return_to
    assert body["output"]["approval_id"] is None


@pytest.mark.parametrize(
    ("scenario", "expected_code", "expected_retryable"),
    [
        ("failed_llm", "LLM_ERROR", True),
        ("429", "LLM_ERROR", True),
        ("failed_timeout", "TIMEOUT", True),
        ("failed_input", "INVALID_INPUT", False),
        ("failed_data_not_found", "DATA_NOT_FOUND", False),
    ],
)
def test_mock_failure_scenarios(client, payload, scenario, expected_code, expected_retryable):
    response = client.post(
        f"/webhook/ag-aud-mock/invoke?mock_scenario={scenario}",
        json=payload,
    )

    assert response.status_code == 200
    body = response.json()
    assert validate_response_schema(body) == []
    assert body["status"] == "failed"
    assert body["output"] is None
    assert body["error"]["code"] == expected_code
    assert body["error"]["retryable"] is expected_retryable


def test_mock_unknown_scenario_returns_http_200_invalid_input(client, payload):
    payload["input"]["mock_scenario"] = "does_not_exist"

    response = client.post("/webhook/ag-aud-mock/invoke", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert validate_response_schema(body) == []
    assert body["status"] == "failed"
    assert body["error"]["code"] == "INVALID_INPUT"


def test_traces_lookup_endpoint_reconstructs_execution(client, payload):
    client.post("/webhook/ag-aud/invoke", json=payload)

    response = client.get(f"/webhook/ag-aud/traces/{payload['execution_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["execution_id"] == payload["execution_id"]
    assert body["count"] == 1
    assert body["traces"][0]["status"] == "completed"
