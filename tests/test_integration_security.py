"""Acceptance tests for configuration and signing-key security.

The integration contract forbids credentials in source code, requires an
ephemeral key only outside production, and makes production fail fast when the
signing key or a durable trace backend is missing.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.config import PROJECT_ROOT, Settings
from app.main import app

APP_DIR = PROJECT_ROOT / "app"
OLD_DEVELOPMENT_KEY = "dev-insecure-auditor-signing-key"

NEW_ENVIRONMENT_VARIABLES = (
    "AUDITOR_ENV",
    "AUDITOR_DATABASE_URL",
    "AUDITOR_TRACE_BACKEND",
    "AUDITOR_DB_STATEMENT_TIMEOUT_MS",
    "AUDITOR_ALLOW_EPHEMERAL_TRACE",
    "AUDITOR_AI_FAILURE_POLICY",
    "AUDITOR_MOCK_ENABLED",
)


def secret_value(value) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else str(value)


@pytest.fixture(autouse=True)
def clean_contract_environment(monkeypatch):
    for name in NEW_ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("AUDITOR_SIGNING_KEY", raising=False)
    monkeypatch.delenv("AI_KEY", raising=False)
    monkeypatch.delenv("AUDITOR_AI_KEY", raising=False)
    monkeypatch.delenv("AUDITOR_AI_ENABLED", raising=False)
    return monkeypatch


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


# ---------------------------------------------------------------------------
# No secrets in the source tree
# ---------------------------------------------------------------------------


def test_the_old_hardcoded_signing_key_is_gone_from_the_source():
    assert OLD_DEVELOPMENT_KEY not in "\n".join(
        path.read_text(encoding="utf-8")
        for path in APP_DIR.glob("*.py")
    )


def test_config_module_no_longer_exports_a_development_signing_key():
    import app.config as config_module

    assert not hasattr(config_module, "DEVELOPMENT_SIGNING_KEY")


def test_documented_environment_variables_exist_in_settings():
    settings = make_settings()

    assert hasattr(settings, "env")
    assert hasattr(settings, "database_url")
    assert hasattr(settings, "trace_backend")
    assert hasattr(settings, "db_statement_timeout_ms")
    assert hasattr(settings, "allow_ephemeral_trace")
    assert hasattr(settings, "ai_failure_policy")
    assert hasattr(settings, "mock_enabled")


def test_contract_defaults_are_safe_for_development():
    settings = make_settings()

    assert settings.env in {"development", "test"}
    assert settings.trace_backend == "jsonl"
    assert settings.db_statement_timeout_ms == 2000
    assert settings.allow_ephemeral_trace is False
    assert settings.ai_failure_policy == "fail"
    assert settings.mock_enabled is False
    assert settings.database_url is None


# ---------------------------------------------------------------------------
# Signing key handling
# ---------------------------------------------------------------------------


def test_configured_signing_key_is_a_secret_and_never_repr_visible():
    settings = make_settings(signing_key="configured-secret-value")

    assert isinstance(settings.signing_key, SecretStr)
    assert settings.using_development_key is False
    assert secret_value(settings.resolved_signing_key) == "configured-secret-value"
    assert "configured-secret-value" not in repr(settings)
    assert "configured-secret-value" not in str(settings)


def test_development_without_a_key_uses_a_stable_ephemeral_key():
    first = make_settings(env="development", signing_key=None)
    second = make_settings(env="development", signing_key=None)

    first_key = secret_value(first.resolved_signing_key)
    second_key = secret_value(second.resolved_signing_key)

    assert first.using_development_key is True
    assert first_key
    assert first_key == second_key
    assert first_key != OLD_DEVELOPMENT_KEY
    assert first_key not in repr(first)
    assert first_key not in str(first)


def test_blank_signing_key_is_treated_as_missing():
    settings = make_settings(env="development", signing_key="   ")

    assert settings.using_development_key is True
    assert secret_value(settings.resolved_signing_key) != OLD_DEVELOPMENT_KEY


def test_ephemeral_key_warning_never_contains_the_key(client, payload, monkeypatch):
    monkeypatch.delenv("AUDITOR_SIGNING_KEY", raising=False)

    response = client.post("/webhook/ag-aud/invoke", json=payload)
    body = response.json()
    signing_key = secret_value(make_settings(env="development").resolved_signing_key)

    assert response.status_code == 200
    assert any("AUDITOR_SIGNING_KEY" in warning for warning in body["warnings"])
    assert signing_key not in response.text
    assert signing_key not in str(body["warnings"])


# ---------------------------------------------------------------------------
# Environment, policy and backend validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("env", ["development", "test", "production"])
def test_supported_environment_names(env):
    assert make_settings(env=env).env == env


@pytest.mark.parametrize("backend", ["jsonl", "postgres", "both"])
def test_supported_trace_backends(backend):
    assert make_settings(trace_backend=backend).trace_backend == backend


def test_unknown_trace_backend_is_rejected():
    with pytest.raises(ValidationError):
        make_settings(trace_backend="redis")


@pytest.mark.parametrize("policy", ["fail", "fallback"])
def test_supported_ai_failure_policies(policy):
    assert make_settings(ai_failure_policy=policy).ai_failure_policy == policy


def test_unknown_ai_failure_policy_is_rejected():
    with pytest.raises(ValidationError):
        make_settings(ai_failure_policy="ignore")


@pytest.mark.parametrize("raw", ["true", "TRUE", "1", "yes"])
def test_mock_enabled_boolean_parsing(monkeypatch, raw):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", raw)

    assert make_settings().mock_enabled is True


@pytest.mark.parametrize("raw", ["false", "FALSE", "0", "no"])
def test_mock_disabled_boolean_parsing(monkeypatch, raw):
    monkeypatch.setenv("AUDITOR_MOCK_ENABLED", raw)

    assert make_settings().mock_enabled is False


@pytest.mark.parametrize("raw", ["1", "2000", "5000"])
def test_statement_timeout_accepts_positive_integers(monkeypatch, raw):
    monkeypatch.setenv("AUDITOR_DB_STATEMENT_TIMEOUT_MS", raw)

    assert make_settings().db_statement_timeout_ms == int(raw)


def test_statement_timeout_must_be_positive(monkeypatch):
    monkeypatch.setenv("AUDITOR_DB_STATEMENT_TIMEOUT_MS", "0")

    with pytest.raises(ValidationError):
        make_settings()


# ---------------------------------------------------------------------------
# Production startup guards
# ---------------------------------------------------------------------------


def test_production_without_signing_key_fails_to_start(monkeypatch):
    monkeypatch.setenv("AUDITOR_ENV", "production")
    monkeypatch.setenv("AUDITOR_ALLOW_EPHEMERAL_TRACE", "true")
    monkeypatch.delenv("AUDITOR_SIGNING_KEY", raising=False)

    with pytest.raises(Exception) as excinfo:
        with TestClient(app):
            pass

    assert "AUDITOR_SIGNING_KEY" in str(excinfo.value)


def test_production_without_database_or_ephemeral_override_fails_to_start(monkeypatch):
    monkeypatch.setenv("AUDITOR_ENV", "production")
    monkeypatch.setenv("AUDITOR_SIGNING_KEY", "production-signing-key")
    monkeypatch.delenv("AUDITOR_DATABASE_URL", raising=False)
    monkeypatch.setenv("AUDITOR_ALLOW_EPHEMERAL_TRACE", "false")

    with pytest.raises(Exception) as excinfo:
        with TestClient(app):
            pass

    assert "AUDITOR_DATABASE_URL" in str(excinfo.value)


def test_production_starts_with_a_signing_key_and_ephemeral_trace_override(
    monkeypatch,
):
    monkeypatch.setenv("AUDITOR_ENV", "production")
    monkeypatch.setenv("AUDITOR_SIGNING_KEY", "production-signing-key")
    monkeypatch.setenv("AUDITOR_ALLOW_EPHEMERAL_TRACE", "true")
    monkeypatch.setenv("AUDITOR_TRACE_BACKEND", "jsonl")

    with TestClient(app) as production_client:
        response = production_client.get("/webhook/ag-aud/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "agent_id": "AG-AUD"}


# ---------------------------------------------------------------------------
# Documentation of the variables
# ---------------------------------------------------------------------------


def test_env_example_documents_every_new_contract_variable():
    content = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")

    for name in NEW_ENVIRONMENT_VARIABLES:
        assert name in content


def test_env_example_does_not_contain_real_credentials():
    content = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")

    assert "sk-" not in content
    assert "AIza" not in content
    assert OLD_DEVELOPMENT_KEY not in content


def test_readme_documents_the_canonical_routes():
    content = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    assert "/webhook/ag-aud/health" in content
    assert "/webhook/ag-aud/invoke" in content
    assert "/webhook/ag-aud-mock/invoke" in content
