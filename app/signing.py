"""Approval identifiers, content hashing, and HMAC signing.

Canonical content formula: SHA-256(asset_url + separator + caption).
Default separator is "\n" to provide domain separation between asset_url and
caption; configurable via AUDITOR_HASH_SEPARATOR if AG-PUB agrees on another
delimiter.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime

from .models import now_ve


def canonical_content(asset_url: str, caption: str, separator: str = "\n") -> str:
    """Canonical byte sequence hashed by AG-AUD and recomputed by AG-PUB."""

    return f"{asset_url}{separator}{caption}"


def compute_content_hash(
    asset_url: str,
    caption: str,
    separator: str = "\n",
) -> str:
    payload = canonical_content(asset_url, caption, separator=separator).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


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
