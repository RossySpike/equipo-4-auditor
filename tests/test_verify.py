"""Tests for the AG-PUB verification endpoint (/webhook/ag-aud/verify and /verify)."""

from __future__ import annotations

from app.signing import compute_content_hash


def test_verify_accepts_valid_approval_and_matching_content(client, payload):
    audit_resp = client.post("/webhook/ag-aud/invoke", json=payload).json()
    out = audit_resp["output"]

    verify_resp = client.post(
        "/webhook/ag-aud/verify",
        json={
            "approval_id": out["approval_id"],
            "asset_url": payload["input"]["borrador"]["asset_url"],
            "caption": payload["input"]["copy"]["caption"],
            "alt_text": payload["input"]["borrador"]["alt_text"],
            "content_hash": out["content_hash"],
            "content_signature": out["content_signature"],
        },
    )

    assert verify_resp.status_code == 200
    body = verify_resp.json()
    assert body["valid"] is True
    assert body["approval_id"] == out["approval_id"]
    assert body["execution_id"] == payload["execution_id"]
    assert body["expected_content_hash"] == out["content_hash"]
    assert body["signature_valid"] is True
    assert body["verified_at"].endswith("-04:00")


def test_verify_accepts_content_hash_without_sha256_prefix(client, payload):
    out = client.post("/webhook/ag-aud/invoke", json=payload).json()["output"]
    raw_hex = out["content_hash"].removeprefix("sha256:")

    verify_resp = client.post(
        "/webhook/ag-aud/verify",
        json={
            "approval_id": out["approval_id"],
            "asset_url": payload["input"]["borrador"]["asset_url"],
            "caption": payload["input"]["copy"]["caption"],
            "alt_text": payload["input"]["borrador"]["alt_text"],
            "content_hash": raw_hex,
        },
    )

    assert verify_resp.status_code == 200
    assert verify_resp.json()["valid"] is True


def test_verify_rejects_tampered_caption(client, payload):
    audit_resp = client.post("/webhook/ag-aud/invoke", json=payload).json()
    out = audit_resp["output"]

    verify_resp = client.post(
        "/webhook/ag-aud/verify",
        json={
            "approval_id": out["approval_id"],
            "asset_url": payload["input"]["borrador"]["asset_url"],
            "caption": "Caption alterado maliciosamente con 90% OFF!",
            "alt_text": payload["input"]["borrador"]["alt_text"],
            "content_hash": out["content_hash"],
        },
    )

    assert verify_resp.status_code == 200
    body = verify_resp.json()
    assert body["valid"] is False
    assert "no coincide" in body["reason"].lower()


def test_verify_rejects_unknown_approval_id(client, payload):
    verify_resp = client.post(
        "/verify",
        json={
            "approval_id": "APP-20261111-deadbeef",
            "asset_url": payload["input"]["borrador"]["asset_url"],
            "caption": payload["input"]["copy"]["caption"],
            "alt_text": payload["input"]["borrador"]["alt_text"],
        },
    )

    assert verify_resp.status_code == 200
    body = verify_resp.json()
    assert body["valid"] is False
    assert "no encontrado" in body["reason"].lower()


def test_verify_rejects_invalid_signature(client, payload):
    audit_resp = client.post("/webhook/ag-aud/invoke", json=payload).json()
    out = audit_resp["output"]

    verify_resp = client.post(
        "/webhook/ag-aud/verify",
        json={
            "approval_id": out["approval_id"],
            "asset_url": payload["input"]["borrador"]["asset_url"],
            "caption": payload["input"]["copy"]["caption"],
            "alt_text": payload["input"]["borrador"]["alt_text"],
            "content_hash": out["content_hash"],
            "content_signature": "0" * 64,
        },
    )

    assert verify_resp.status_code == 200
    body = verify_resp.json()
    assert body["valid"] is False
    assert body["signature_valid"] is False


def test_verify_handles_malformed_body_with_http_200(client):
    verify_resp = client.post(
        "/webhook/ag-aud/verify",
        content="{broken",
        headers={"content-type": "application/json"},
    )

    assert verify_resp.status_code == 200
    assert verify_resp.json()["valid"] is False


def test_content_hash_matches_ag_pub_canonical_json_formula(client, payload):
    out = client.post("/webhook/ag-aud/invoke", json=payload).json()["output"]
    expected = compute_content_hash(
        payload["input"]["borrador"]["asset_url"],
        payload["input"]["copy"]["caption"],
        payload["input"]["borrador"]["alt_text"],
    )
    assert out["content_hash"] == expected
