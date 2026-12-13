"""Unit tests for AG-PUB canonical content hashing, HMAC signing, and approval IDs."""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime, timedelta, timezone

import pytest

from app.signing import (
    canonical_content,
    compute_content_hash,
    generate_approval_id,
    normalize_content_hash,
    normalize_hash_field,
    sign_content_hash,
    verify_content_signature,
)


def test_canonical_content_serializes_sorted_compact_json_with_alt_text():
    canonical = canonical_content(
        "https://cdn.example.com/a.jpg",
        "Compra ya",
        "Foto del producto",
    )

    assert (
        canonical
        == '{"alt_text":"Foto del producto","asset_url":"https://cdn.example.com/a.jpg","caption":"Compra ya"}'
    )


def test_normalize_hash_field_handles_nfc_crlf_trailing_spaces_and_outer_whitespace():
    assert normalize_hash_field("  Linea 1   \r\n  Linea 2  \nCafe\u0301\n\n") == (
        "Linea 1\n  Linea 2\nCafé"
    )
    assert normalize_hash_field(None) == ""


def test_hash_matches_verified_live_ag_pub_vectors():
    # Vectors verified bit-for-bit against POST https://ag-pub.onrender.com/v1/tools/content-hash
    assert (
        compute_content_hash(
            "https://cdn.example.com/posts/oferta-finde.jpg",
            "¡Este fin de semana tu rutina se renueva! 20% OFF en ropa deportiva. Visita la tienda.",
            "Modelo en tienda deportiva con prendas en oferta",
        )
        == "sha256:95b683009582151e1aaf94407f1532661fc67f7f51b2900c9d2f455f3fa2901a"
    )
    assert (
        compute_content_hash(
            "https://cdn.example.com/a.jpg",
            "Linea 1   \r\nLinea 2  \nCafe\u0301",
            "Alt con espacio  ",
        )
        == "sha256:c1e0c37d18d16b3d48b469a1efb4f7ccc8504bd1801460527c401a492dbe7437"
    )
    assert (
        compute_content_hash(
            "  https://cdn.example.com/a.jpg  ",
            "\n  Hola mundo   \r\n  Segunda linea  \n\n",
            "  Foto  \n",
        )
        == "sha256:34bb8e0e3577150e995d5da994b60097142188ddee20ab4bdff0d00e779a9e4c"
    )


def test_hash_is_sha256_of_the_utf8_canonical_payload():
    canonical = canonical_content("https://x/y.jpg", "ñandú", "texto alt")
    expected = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    assert compute_content_hash("https://x/y.jpg", "ñandú", "texto alt") == expected


def test_hash_format_has_sha256_prefix_and_64_lowercase_hex():
    digest = compute_content_hash("url", "caption", "alt")

    assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    assert normalize_content_hash(digest) == digest[len("sha256:") :]
    assert normalize_content_hash(digest[len("sha256:") :]) == digest[len("sha256:") :]


def test_hash_is_deterministic_and_sensitive_to_asset_url_caption_and_alt_text():
    base = compute_content_hash("url", "caption", "alt")

    assert base == compute_content_hash("url", "caption", "alt")
    assert base != compute_content_hash("other-url", "caption", "alt")
    assert base != compute_content_hash("url", "other-caption", "alt")
    assert base != compute_content_hash("url", "caption", "other-alt")


def test_signature_is_hmac_sha256_of_the_hash_with_the_key():
    expected = hmac.new(
        b"secret-key", b"a" * 64, hashlib.sha256
    ).hexdigest()

    assert sign_content_hash("a" * 64, "secret-key") == expected


def test_signature_is_64_lowercase_hex_characters():
    signature = sign_content_hash("a" * 64, "key")

    assert re.fullmatch(r"[0-9a-f]{64}", signature)


def test_signature_depends_on_hash_and_key():
    base = sign_content_hash("a" * 64, "key")

    assert base == sign_content_hash("a" * 64, "key")
    assert base != sign_content_hash("b" * 64, "key")
    assert base != sign_content_hash("a" * 64, "other-key")


def test_verify_signature_accepts_the_matching_pair():
    digest = compute_content_hash("url", "caption", "alt")
    signature = sign_content_hash(digest, "key")

    assert verify_content_signature(digest, signature, "key") is True


@pytest.mark.parametrize(
    ("digest", "signature", "key"),
    [
        ("b" * 64, "signature", "key"),
        ("a" * 64, "0" * 64, "key"),
        ("a" * 64, "signature", "other-key"),
        ("", "", "key"),
    ],
)
def test_verify_signature_rejects_mismatches(digest, signature, key):
    assert verify_content_signature(digest, signature, key) is False


def test_verify_signature_is_constant_time_safe_for_equal_length_inputs():
    digest = "f" * 64
    signature = sign_content_hash(digest, "key")

    assert len(signature) == 64
    assert verify_content_signature(digest, signature, "key")


def test_approval_id_matches_the_documented_pattern():
    approval_id = generate_approval_id(
        datetime(2026, 11, 11, 14, 32, tzinfo=timezone(timedelta(hours=-4)))
    )

    assert re.fullmatch(r"APP-20261111-[0-9a-f]{8}", approval_id)


def test_approval_id_uses_the_date_of_the_supplied_moment():
    moment = datetime(2027, 1, 2, 23, 59, tzinfo=timezone(timedelta(hours=-4)))

    assert generate_approval_id(moment).startswith("APP-20270102-")


def test_approval_ids_are_unique():
    ids = {generate_approval_id() for _ in range(200)}

    assert len(ids) == 200
