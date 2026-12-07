"""Acceptance tests for the AG-AUD integration contract.

These tests encode the operational agreement in ``prompt.md`` and the
``align-integration-contract`` OpenSpec change.  They are intentionally written
against the public HTTP surface (routes, envelope, statuses, timestamps,
latency and trace) so they keep working when the internal modules are
refactored.
"""

from __future__ import annotations

import importlib
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.main import app

HEALTH = "/webhook/ag-aud/health"
INVOKE = "/webhook/ag-aud/invoke"
MOCK = "/webhook/ag-aud-mock/invoke"

ENVELOPE_FIELDS = {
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

OUTPUT_FIELDS = {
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
# Helpers
# ---------------------------------------------------------------------------


def assert_envelope(body: dict) -> None:
    assert ENVELOPE_FIELDS <= set(body)
    assert OUTPUT_FIELDS <= set(body["output"])
    assert body["contract_version"] == "1.0"
    assert body["agent_id"] == "AG-AUD"
    assert body["status"] in {"completed", "needs_info", "rejected", "failed"}
    assert isinstance(body["data_sources"], list)
    assert isinstance(body["warnings"], list)


def assert_failed(body: dict, *, retryable: bool, code: str | None = None) -> None:
    assert_envelope(body)
    assert body["status"] == "failed"
    assert body["output"]["veredicto"] is None
    assert body["output"]["score"] is None
    assert body["error"] is not None
    assert isinstance(body["error"]["retryable"], bool)
    assert body["error"]["retryable"] is retryable
    if code is not None:
        assert body["error"]["code"] == code


def assert_needs_info(body: dict) -> None:
    assert_envelope(body)
    assert body["status"] == "needs_info"
    output = body["output"]
    assert output["veredicto"] is None
    assert output["score"] is None
    assert output["return_to"] is None
    assert output["approval_id"] is None
    assert output["content_hash"] is None
    assert output["content_signature"] is None
    assert output["checks"] == []
    assert output["hallazgos"] == []
    assert output["missing_info"]
    assert body["error"] is None


def assert_offset(value: str, hours: int = -4) -> None:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.utcoffset() == timedelta(hours=hours)


def read_trace(path: str) -> list[dict]:
    trace = Path(path)
    if not trace.exists():
        return []
    return [
        json.loads(line)
        for line in trace.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class _RaisingAuditor:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def review(self, request):
        raise self.error


def patch_ai_builder(monkeypatch, auditor) -> None:
    """Replace the Gemini builder wherever the application imports it."""

    builder = lambda settings: auditor  # noqa: E731
    patched = False
    for module_name in ("app.service", "app.routes", "app.gemini"):
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError:
            continue
        if hasattr(module, "build_gemini_auditor"):
            monkeypatch.setattr(module, "build_gemini_auditor", builder)
            patched = True
    assert patched, "the AI builder is not imported through a patchable module"


# ---------------------------------------------------------------------------
# Canonical routes and legacy aliases
# ---------------------------------------------------------------------------


def test_canonical_health_route_returns_the_contract_health_body(client):
    response = client.get(HEALTH)

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "agent_id": "AG-AUD"}


def test_legacy_health_route_matches_the_canonical_route(client):
    canonical = client.get(HEALTH)
    legacy = client.get("/health")

    assert legacy.status_code == canonical.status_code == 200
    assert legacy.json() == canonical.json()


def test_canonical_invoke_route_returns_a_valid_audit_envelope(client, payload):
    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert_envelope(body)
    assert body["execution_id"] == payload["execution_id"]
    assert body["status"] == "completed"
    assert body["output"]["veredicto"] == "APROBADO"
    assert len(body["output"]["checks"]) == 7
    assert body["output"]["missing_info"] == []


def test_legacy_invoke_route_matches_the_canonical_route(client, payload):
    canonical = client.post(INVOKE, json=payload).json()
    legacy = client.post("/invoke", json=payload).json()

    assert legacy["execution_id"] == canonical["execution_id"]
    assert legacy["status"] == canonical["status"]
    assert legacy["output"]["veredicto"] == canonical["output"]["veredicto"]
    assert legacy["output"]["score"] == canonical["output"]["score"]
    assert legacy["output"]["checks"] == canonical["output"]["checks"]
    assert legacy["output"]["hallazgos"] == canonical["output"]["hallazgos"]
    assert legacy["data_sources"] == canonical["data_sources"]


def test_openapi_publishes_the_canonical_routes_and_hides_the_aliases(client):
    specification = client.get("/openapi.json").json()
    paths = specification["paths"]

    assert specification["info"]["title"] == "AG-AUD Auditor API"
    assert specification["info"]["version"] == "1.0.0"
    assert HEALTH in paths
    assert INVOKE in paths
    assert MOCK in paths
    assert "/health" not in paths
    assert "/invoke" not in paths


def test_health_does_not_write_a_trace_or_touch_the_database(client, trace_path, monkeypatch):
    monkeypatch.setenv("AUDITOR_TRACE_BACKEND", "postgres")
    monkeypatch.setenv(
        "AUDITOR_DATABASE_URL",
        "postgresql://user:password@127.0.0.1:1/not-a-real-database",
    )

    response = client.get(HEALTH)

    assert response.status_code == 200
    assert read_trace(trace_path) == []


# ---------------------------------------------------------------------------
# Every request that reaches invoke answers HTTP 200
# ---------------------------------------------------------------------------


def test_malformed_json_returns_http_200_with_failed_invalid_request(client):
    response = client.post(
        INVOKE, content="{not-json", headers={"content-type": "application/json"}
    )

    assert response.status_code == 200
    assert_failed(response.json(), retryable=False, code="INVALID_REQUEST")


def test_empty_body_returns_http_200_with_failed_invalid_request(client):
    response = client.post(
        INVOKE, content=b"", headers={"content-type": "application/json"}
    )

    assert response.status_code == 200
    assert_failed(response.json(), retryable=False, code="INVALID_REQUEST")


def test_non_object_json_returns_http_200_with_failed_invalid_request(client):
    response = client.post(INVOKE, json=["not", "an", "envelope"])

    assert response.status_code == 200
    assert_failed(response.json(), retryable=False, code="INVALID_REQUEST")


@pytest.mark.parametrize(
    "field", ["contract_version", "execution_id", "step", "iteration", "agent_id"]
)
def test_missing_envelope_fields_return_http_200_failed(client, payload, field):
    del payload[field]

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert_failed(response.json(), retryable=False, code="INVALID_REQUEST")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("contract_version",), "2.0"),
        (("contract_version",), None),
        (("agent_id",), "AG-ORQ"),
        (("execution_id",), ""),
        (("execution_id",), "   "),
        (("step",), 0),
        (("step",), -1),
        (("iteration",), 0),
        (("iteration",), -2),
        (("sent_at",), "not-a-date"),
        (("input", "copy", "hashtags"), "no-list"),
        (("input", "copy", "hashtags"), [1, 2]),
        (("input", "copy", "facts_used"), "FACT-1"),
        (("input", "context_pack", "empresa"), 123),
    ],
)
def test_structurally_invalid_values_return_http_200_failed(
    client, payload, path, value
):
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert_failed(response.json(), retryable=False, code="INVALID_REQUEST")


def test_invalid_requests_do_not_execute_audit_checks(client, payload):
    payload["contract_version"] = "9.9"

    body = client.post(INVOKE, json=payload).json()

    assert_failed(body, retryable=False, code="INVALID_REQUEST")
    assert body["output"]["checks"] == []
    assert body["output"]["hallazgos"] == []


def test_failed_envelope_never_leaks_internal_details(client, payload):
    payload["agent_id"] = "AG-ORQ"

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert_failed(body, retryable=False, code="INVALID_REQUEST")
    assert "Traceback" not in response.text
    assert "pydantic" not in response.text.lower()
    assert str(Path.cwd()) not in response.text


# ---------------------------------------------------------------------------
# needs_info and output.missing_info
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("section", ["brief", "borrador", "copy", "context_pack"])
def test_missing_input_sections_return_needs_info(client, payload, section):
    del payload["input"][section]

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert_needs_info(body)
    assert f"input.{section}" in body["output"]["missing_info"]


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (("brief", "objetivo"), "input.brief.objetivo"),
        (("brief", "audiencia"), "input.brief.audiencia"),
        (("borrador", "asset_url"), "input.borrador.asset_url"),
        (("copy", "caption"), "input.copy.caption"),
    ],
)
def test_missing_business_fields_return_needs_info(client, payload, path, expected):
    target = payload["input"]
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert_needs_info(body)
    assert expected in body["output"]["missing_info"]


def test_multiple_missing_business_fields_are_reported_in_canonical_order(
    client, payload
):
    del payload["input"]["brief"]["objetivo"]
    del payload["input"]["borrador"]["asset_url"]
    del payload["input"]["copy"]["caption"]

    body = client.post(INVOKE, json=payload).json()

    assert_needs_info(body)
    assert body["output"]["missing_info"] == [
        "input.brief.objetivo",
        "input.borrador.asset_url",
        "input.copy.caption",
    ]


def test_missing_input_object_reports_all_four_sections(client, payload):
    del payload["input"]

    body = client.post(INVOKE, json=payload).json()

    assert_needs_info(body)
    assert body["output"]["missing_info"] == [
        "input.brief",
        "input.borrador",
        "input.copy",
        "input.context_pack",
    ]


def test_empty_context_pack_is_auditable_and_not_missing_info(client, payload):
    payload["input"]["context_pack"] = {}

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] in {"completed", "rejected"}
    assert body["output"]["veredicto"] is not None
    assert body["output"]["missing_info"] == []


@pytest.mark.parametrize("path", [INVOKE, "/invoke"])
def test_needs_info_is_served_on_both_invoke_routes(client, payload, path):
    del payload["input"]["copy"]["caption"]

    body = client.post(path, json=payload).json()

    assert_needs_info(body)


# ---------------------------------------------------------------------------
# failed / LLM_ERROR / retryable
# ---------------------------------------------------------------------------


def test_ai_enabled_without_credential_returns_failed_llm_error(
    client, payload, monkeypatch
):
    monkeypatch.setenv("AUDITOR_AI_ENABLED", "true")
    monkeypatch.setenv("AI_KEY", "")
    monkeypatch.delenv("AUDITOR_AI_KEY", raising=False)

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert_failed(response.json(), retryable=False, code="LLM_ERROR")


def test_transient_ai_failure_returns_retryable_llm_error(
    client, payload, monkeypatch
):
    monkeypatch.setenv("AUDITOR_AI_ENABLED", "true")
    monkeypatch.setenv("AI_KEY", "test-ai-key")
    monkeypatch.setenv("AUDITOR_AI_FAILURE_POLICY", "fail")
    patch_ai_builder(monkeypatch, _RaisingAuditor(TimeoutError("provider timeout")))

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert_failed(response.json(), retryable=True, code="LLM_ERROR")


def test_ai_failure_message_does_not_leak_the_credential_or_prompt(
    client, payload, monkeypatch, caplog
):
    secret = "sk-integration-secret-123456789"
    monkeypatch.setenv("AUDITOR_AI_ENABLED", "true")
    monkeypatch.setenv("AI_KEY", secret)
    monkeypatch.setenv("AUDITOR_AI_FAILURE_POLICY", "fail")
    patch_ai_builder(
        monkeypatch,
        _RaisingAuditor(TimeoutError(f"provider failed with {secret}")),
    )

    with caplog.at_level(logging.DEBUG):
        response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert_failed(response.json(), retryable=True, code="LLM_ERROR")
    assert secret not in response.text
    assert secret not in caplog.text
    assert payload["input"]["copy"]["caption"] not in response.text


def test_ai_failure_policy_fallback_is_explicit_opt_in(
    client, payload, monkeypatch
):
    monkeypatch.setenv("AUDITOR_AI_ENABLED", "true")
    monkeypatch.setenv("AI_KEY", "test-ai-key")
    monkeypatch.setenv("AUDITOR_AI_FAILURE_POLICY", "fallback")
    patch_ai_builder(monkeypatch, _RaisingAuditor(TimeoutError("provider timeout")))

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert_envelope(body)
    assert body["status"] in {"completed", "rejected"}
    assert body["output"]["veredicto"] in {"APROBADO", "RECHAZADO"}
    assert body["error"] is None
    assert any("IA" in warning or "Gemini" in warning for warning in body["warnings"])


def test_ai_disabled_never_emits_llm_error(client, payload, monkeypatch):
    monkeypatch.setenv("AUDITOR_AI_ENABLED", "false")
    patch_ai_builder(
        monkeypatch,
        _RaisingAuditor(AssertionError("AI must not be called when disabled")),
    )

    body = client.post(INVOKE, json=payload).json()

    assert body["status"] == "completed"
    assert body["error"] is None


# ---------------------------------------------------------------------------
# Timestamps in UTC-04:00
# ---------------------------------------------------------------------------


def test_response_timestamps_serialize_with_minus_four_offset(client, payload):
    body = client.post(INVOKE, json=payload).json()

    assert body["started_at"].endswith("-04:00")
    assert body["finished_at"].endswith("-04:00")
    assert_offset(body["started_at"])
    assert_offset(body["finished_at"])
    assert datetime.fromisoformat(body["started_at"]) <= datetime.fromisoformat(
        body["finished_at"]
    )


def test_approval_id_date_matches_the_minus_four_calendar_date(client, payload):
    body = client.post(INVOKE, json=payload).json()
    approval_id = body["output"]["approval_id"]
    local_date = datetime.fromisoformat(body["started_at"]).strftime("%Y%m%d")

    assert approval_id == f"APP-{local_date}-{approval_id.split('-')[-1]}"


def test_trace_timestamps_serialize_with_minus_four_offset(client, payload, trace_path):
    client.post(INVOKE, json=payload)

    record = read_trace(trace_path)[0]
    assert record["started_at"].endswith("-04:00")
    assert record["finished_at"].endswith("-04:00")
    assert_offset(record["started_at"])
    assert_offset(record["finished_at"])


# ---------------------------------------------------------------------------
# Deterministic mock endpoint
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "status", "verdict"),
    [
        ("completed", "completed", "APROBADO"),
        ("rejected", "rejected", "RECHAZADO"),
        ("failed", "failed", None),
        ("needs_info", "needs_info", None),
    ],
)
def test_mock_returns_a_valid_envelope_for_every_scenario(
    client, monkeypatch, scenario, status, verdict
):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", "true")

    response = client.post(MOCK, params={"scenario": scenario})

    assert response.status_code == 200
    body = response.json()
    assert_envelope(body)
    assert body["status"] == status
    assert body["output"]["veredicto"] == verdict
    if status == "failed":
        assert body["error"] is not None
        assert body["error"]["code"]
        assert isinstance(body["error"]["retryable"], bool)
    elif status == "needs_info":
        assert body["output"]["missing_info"]
        assert body["error"] is None
    else:
        assert body["error"] is None


def test_mock_accepts_the_scenario_in_the_body(client, monkeypatch):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", "true")

    body = client.post(MOCK, json={"scenario": "rejected"}).json()

    assert body["status"] == "rejected"
    assert body["output"]["veredicto"] == "RECHAZADO"


def test_mock_accepts_the_legacy_mock_scenario_body_field(client, monkeypatch):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", "true")

    body = client.post(MOCK, json={"mock_scenario": "needs_info"}).json()

    assert body["status"] == "needs_info"
    assert body["output"]["missing_info"]


def test_mock_defaults_to_completed_for_missing_or_unknown_scenarios(
    client, monkeypatch
):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", "true")

    for response in (
        client.post(MOCK),
        client.post(MOCK, params={"scenario": "not-a-scenario"}),
        client.post(MOCK, json={"scenario": "not-a-scenario"}),
    ):
        body = response.json()
        assert response.status_code == 200
        assert body["status"] == "completed"
        assert body["output"]["veredicto"] == "APROBADO"


def test_mock_echoes_a_supplied_execution_id(client, monkeypatch):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", "true")

    body = client.post(
        MOCK, json={"scenario": "completed", "execution_id": "EXE-MOCK-42"}
    ).json()

    assert body["execution_id"] == "EXE-MOCK-42"


def test_mock_has_no_audit_ai_or_trace_side_effects(
    client, monkeypatch, trace_path
):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", "true")

    def forbidden(*args, **kwargs):
        raise AssertionError("the mock must not execute the audit pipeline")

    for module_name in ("app.service", "app.checks"):
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError:
            continue
        if hasattr(module, "run_checks"):
            monkeypatch.setattr(module, "run_checks", forbidden)
    patch_ai_builder(monkeypatch, _RaisingAuditor(AssertionError("AI must not run")))

    response = client.post(MOCK, params={"scenario": "completed"})

    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert read_trace(trace_path) == []


def test_mock_response_is_not_cached(client, monkeypatch):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", "true")

    response = client.post(MOCK, params={"scenario": "completed"})

    assert response.headers.get("cache-control") == "no-store"


# ---------------------------------------------------------------------------
# Latency measurement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "request_factory",
    [
        lambda client, payload: client.post(INVOKE, json=payload),
        lambda client, payload: client.post(
            INVOKE, content="not-json", headers={"content-type": "application/json"}
        ),
        lambda client, payload: client.post(
            INVOKE, json={**payload, "input": {"brief": payload["input"]["brief"]}}
        ),
    ],
    ids=["completed", "failed", "needs_info"],
)
def test_invoke_responses_expose_a_non_negative_latency_header(
    client, payload, request_factory
):
    response = request_factory(client, payload)
    latency = response.headers.get("X-Audit-Latency-Ms")

    assert response.status_code == 200
    assert latency is not None
    assert latency.isdigit()
    assert int(latency) >= 0


# ---------------------------------------------------------------------------
# Trace persistence
# ---------------------------------------------------------------------------


def test_completed_trace_record_contains_the_full_contract_and_latency(
    client, payload, trace_path
):
    body = client.post(INVOKE, json=payload).json()

    records = read_trace(trace_path)
    assert len(records) == 1
    record = records[0]
    assert record["execution_id"] == payload["execution_id"]
    assert record["iteration"] == payload["iteration"]
    assert record["step"] == payload["step"]
    assert record["agent_id"] == payload["agent_id"]
    assert record["contract_version"] == "1.0"
    assert record["status"] == "completed"
    assert record["input_payload"]["execution_id"] == payload["execution_id"]
    assert record["output_payload"] == body["output"]
    assert record["data_sources"] == body["data_sources"]
    assert record["warnings"] == body["warnings"]
    assert record["error"] is None
    assert isinstance(record["latency_ms"], int)
    assert record["latency_ms"] >= 0


@pytest.mark.parametrize("status", ["completed", "rejected", "needs_info", "failed"])
def test_every_invocation_writes_exactly_one_trace_record(
    client, payload, trace_path, status
):
    if status == "rejected":
        payload["input"]["copy"]["caption"] = "La nueva colección ya está aquí."
        response = client.post(INVOKE, json=payload)
    elif status == "needs_info":
        del payload["input"]["copy"]["caption"]
        response = client.post(INVOKE, json=payload)
    elif status == "failed":
        response = client.post(
            INVOKE, content="not-json", headers={"content-type": "application/json"}
        )
    else:
        response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert response.json()["status"] == status
    records = read_trace(trace_path)
    assert len(records) == 1
    assert records[0]["status"] == status
    assert records[0]["execution_id"]
    assert isinstance(records[0]["latency_ms"], int)


def test_needs_info_trace_record_includes_missing_info(client, payload, trace_path):
    del payload["input"]["copy"]["caption"]

    body = client.post(INVOKE, json=payload).json()

    record = read_trace(trace_path)[0]
    assert record["status"] == "needs_info"
    assert record["output_payload"]["missing_info"] == body["output"]["missing_info"]


def test_failed_trace_record_includes_the_error(client, payload, trace_path):
    response = client.post(
        INVOKE, content="not-json", headers={"content-type": "application/json"}
    )
    body = response.json()

    record = read_trace(trace_path)[0]
    assert record["status"] == "failed"
    assert record["error"] == body["error"]
    assert record["input_payload"]["raw_body"] == "not-json"


def test_trace_write_failure_does_not_change_the_audit_response(
    client, payload, trace_path
):
    # Point the JSONL backend at a directory so every write attempt fails.
    Path(trace_path).mkdir(parents=True)

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert body["output"]["veredicto"] == "APROBADO"


def test_postgres_failure_falls_back_to_the_jsonl_backup(
    client, payload, trace_path, monkeypatch
):
    monkeypatch.setenv("AUDITOR_TRACE_BACKEND", "both")
    monkeypatch.setenv(
        "AUDITOR_DATABASE_URL",
        "postgresql://user:password@127.0.0.1:1/not-a-real-database",
    )
    monkeypatch.setenv("AUDITOR_DB_STATEMENT_TIMEOUT_MS", "100")

    response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    records = read_trace(trace_path)
    assert len(records) == 1
    assert records[0]["status"] == "completed"


def test_trace_write_failure_does_not_leak_credentials(
    client, payload, trace_path, monkeypatch, caplog
):
    secret = "postgresql://user:super-secret@example.invalid/db"
    monkeypatch.setenv("AUDITOR_DATABASE_URL", secret)
    Path(trace_path).mkdir(parents=True)

    with caplog.at_level(logging.DEBUG):
        response = client.post(INVOKE, json=payload)

    assert response.status_code == 200
    assert secret not in response.text
    assert "super-secret" not in caplog.text
