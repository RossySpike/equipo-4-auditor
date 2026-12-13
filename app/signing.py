"""Approval identifiers, AG-PUB canonical content hashing, and HMAC signing.

Canonical content_hash algorithm (verified bit-for-bit against AG-PUB
POST /v1/tools/content-hash):
- Normalize `alt_text`, `asset_url`, and `caption`:
  1. Unicode NFC normalization
  2. Convert CRLF/CR line endings to LF (`\\n`)
  3. Strip trailing spaces/tabs per line
  4. Strip outer leading/trailing whitespace
- Serialize canonical JSON object `{"alt_text": ..., "asset_url": ..., "caption": ...}`
  with `ensure_ascii=False`, `sort_keys=True`, `separators=(",", ":")`, UTF-8.
- Hash with SHA-256 and emit `"sha256:<64-hex>"`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import unicodedata
from datetime import datetime

from .models import now_ve


def normalize_hash_field(value: str | None) -> str:
    """Normalize one text field identically to AG-PUB's content-hash tool."""

    if value is None:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip(" \t") for line in text.split("\n")]
    return "\n".join(lines).strip()


def canonical_content(asset_url: str, caption: str, alt_text: str = "") -> str:
    """Canonical JSON string hashed by AG-AUD and recomputed by AG-PUB."""

    payload = {
        "alt_text": normalize_hash_field(alt_text),
        "asset_url": normalize_hash_field(asset_url),
        "caption": normalize_hash_field(caption),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_content_hash(
    asset_url: str,
    caption: str,
    alt_text: str = "",
    *,
    with_prefix: bool = True,
) -> str:
    payload = canonical_content(asset_url, caption, alt_text=alt_text).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    return f"sha256:{digest}" if with_prefix else digest


def normalize_content_hash(value: str | None) -> str:
    """Normalize a content_hash for comparison, accepting with or without `sha256:`."""

    raw = (value or "").strip().lower()
    if raw.startswith("sha256:"):
        return raw[len("sha256:") :]
    return raw


def sign_content_hash(content_hash: str, signing_key: str) -> str:
    return hmac.new(
        signing_key.encode("utf-8"),
        content_hash.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_content_signature(content_hash: str, signature: str, signing_key: str) -> bool:
    expected = sign_content_hash(content_hash, signing_key)
    return hmac.compare_digest(expected, signature)


def generate_approval_id(now: datetime | None = None) -> str:
    moment = now or now_ve()
    return f"APP-{moment.strftime('%Y%m%d')}-{secrets.token_hex(4)}"
