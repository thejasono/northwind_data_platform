from __future__ import annotations

import logging

from fastapi.testclient import TestClient

from app.observability.security_audit import (
    REQUIRED_FIELDS,
    EventType,
    emit_security_audit_event,
)


def test_security_audit_taxonomy_stability():
    assert {member.value for member in EventType} == {
        "auth_missing_key",
        "auth_invalid_key",
        "auth_insufficient_scope",
        "privileged_access_granted",
        "key_store_load",
        "key_store_rotation",
        "api_key_created",
        "api_key_rotated",
        "api_key_revoked",
        "api_key_use_failure",
        "api_key_revocation_effective",
        "api_key_cache_refresh",
        "order_create_success",
        "order_create_failure",
        "inventory_movement_success",
        "inventory_movement_failure",
        "idempotency_replay",
        "idempotency_conflict",
    }


def test_security_audit_event_contains_required_fields(caplog, app_factory):
    caplog.set_level(logging.INFO, logger="security_audit")
    app, _ = app_factory(api_key="expected-key")

    with TestClient(app) as client:
        response = client.get("/api/v1/protected/ping")

    assert response.status_code == 401
    audit_records = [rec for rec in caplog.records if rec.name == "security_audit"]
    assert audit_records

    payload = audit_records[-1].__dict__["security_audit"]
    assert REQUIRED_FIELDS.issubset(payload.keys())
    assert payload["event_type"] == EventType.AUTH_MISSING_KEY.value


def test_security_audit_request_correlation_is_not_unknown(caplog, app_factory):
    caplog.set_level(logging.INFO, logger="security_audit")
    app, _ = app_factory(api_key="expected-key")

    with TestClient(app) as client:
        client.get("/api/v1/protected/ping")

    payloads = [
        rec.__dict__["security_audit"]
        for rec in caplog.records
        if rec.name == "security_audit"
    ]
    assert payloads
    assert all(payload["request_id"] != "unknown" for payload in payloads)


def test_security_audit_rejects_untyped_required_fields():
    try:
        emit_security_audit_event(
            EventType.KEY_STORE_LOAD,
            outcome="info",
            reason_code="source_refresh_ok",
            route="",
            method="KEY_LOAD",
            actor_type="system",
            actor_id_or_role="api_key_store",
        )
    except ValueError as exc:
        assert "must be a non-empty string" in str(exc)
    else:
        raise AssertionError("expected ValueError for invalid required field")


def test_inventory_movement_idempotency_audit_outcomes(
    caplog, app_factory, monkeypatch
):
    caplog.set_level(logging.INFO, logger="security_audit")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    app, _ = app_factory(api_key="write-key", api_key_role="admin")

    payload = {
        "product_id": 10,
        "movement_ts": "2024-01-01T00:00:00Z",
        "delta_qty": 2,
        "reason": "ADJUSTMENT",
    }

    with TestClient(
        app,
        headers={
            "X-API-Key": "write-key",
            "Idempotency-Key": "idem-1",
            "X-Request-ID": "req-idem-1",
        },
    ) as client:
        first = client.post("/api/v1/inventory/movements", json=payload)
        replay = client.post("/api/v1/inventory/movements", json=payload)
        conflict_payload = {**payload, "delta_qty": 3}
        conflict = client.post("/api/v1/inventory/movements", json=conflict_payload)

    assert first.status_code == 201
    assert replay.status_code == 201
    assert conflict.status_code == 409

    payloads = [
        rec.__dict__["security_audit"]
        for rec in caplog.records
        if rec.name == "security_audit"
    ]
    events = [payload["event_type"] for payload in payloads]
    assert EventType.INVENTORY_MOVEMENT_SUCCESS.value in events
    assert EventType.IDEMPOTENCY_REPLAY.value in events
    assert EventType.IDEMPOTENCY_CONFLICT.value in events

    idem_payloads = [
        payload
        for payload in payloads
        if payload["event_type"]
        in {EventType.IDEMPOTENCY_REPLAY.value, EventType.IDEMPOTENCY_CONFLICT.value}
    ]
    assert idem_payloads
    assert all(payload["request_id"] == "req-idem-1" for payload in idem_payloads)
