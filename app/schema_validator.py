"""JSON Schema (Draft 2020-12) validation for AG-AUD contract v1.0 envelopes."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

SCHEMAS_DIR = Path(__file__).resolve().parent.parent / "schemas"


@lru_cache(maxsize=2)
def _load_validator(filename: str) -> Draft202012Validator:
    schema_path = SCHEMAS_DIR / filename
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _format_errors(validator: Draft202012Validator, instance: Any) -> list[str]:
    errors = sorted(
        validator.iter_errors(instance),
        key=lambda err: ([str(p) for p in err.absolute_path], err.message),
    )
    formatted: list[str] = []
    for err in errors:
        path = ".".join(str(part) for part in err.absolute_path) or "<root>"
        formatted.append(f"{path}: {err.message}")
    return formatted


def validate_request_schema(payload: Any) -> list[str]:
    """Validate an incoming raw JSON payload against request.schema.json."""

    return _format_errors(_load_validator("request.schema.json"), payload)


def validate_response_schema(payload: dict[str, Any]) -> list[str]:
    """Validate an outgoing response dict against response.schema.json."""

    return _format_errors(_load_validator("response.schema.json"), payload)
