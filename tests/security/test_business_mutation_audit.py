from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient


class _AuditDb:
    def __init__(self):
        self._idem = {}
        self.mutation_audit_events = []
        self.fail_orders = False
        self.fail_inventory = False

    def _get_pool(self):
        return self

    def check(self):
        return None

    def run_migrations(self, *args, **kwargs):
        return None

    def close(self):
        return None

    def append_business_mutation_audit_event(self, **kwargs):
        self.mutation_audit_events.append(kwargs)

    def get_idempotency_record(self, *, principal_id, route, idempotency_key):
        return self._idem.get((principal_id, route, idempotency_key))

    def save_idempotency_record(self, **kwargs):
        self._idem[
            (kwargs["principal_id"], kwargs["route"], kwargs["idempotency_key"])
        ] = SimpleNamespace(
            request_hash=kwargs["request_hash"],
            status_code=kwargs["status_code"],
            response_payload=kwargs["response_payload"],
        )

    def create_order(self, **kwargs):
        if self.fail_orders:
            raise HTTPException(status_code=400, detail="bad")
        item = SimpleNamespace(
            order_item_id=1,
            product_id=kwargs["items"][0]["product_id"],
            quantity=kwargs["items"][0]["quantity"],
            unit_price=kwargs["items"][0]["unit_price"],
            extended_price=kwargs["items"][0]["unit_price"],
        )
        return SimpleNamespace(
            order_id=1,
            customer_id=kwargs["customer_id"],
            status=kwargs["order_status"],
            order_ts=kwargs["order_ts"],
            created_at=kwargs["order_ts"],
            updated_at=kwargs["order_ts"],
            items=[item],
        )

    def add_inventory_movement(self, **kwargs):
        if self.fail_inventory:
            raise HTTPException(status_code=400, detail="bad")
        return SimpleNamespace(movement_id=1, **kwargs)

    def list_inventory_levels(self, **kwargs):
        return [(1, 10)], 1


def _order_payload():
    return {
        "customer_id": 1,
        "status": "PENDING",
        "order_ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "items": [{"product_id": 1, "quantity": 1, "unit_price": 5.0}],
    }


def test_order_mutation_audit_success_failure_replay_conflict(app_factory, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "false")
    db = _AuditDb()
    app, _ = app_factory(api_key="k1", db_override=db)

    with TestClient(
        app, headers={"X-API-Key": "k1", "X-Request-ID": "req-order-1"}
    ) as client:
        success = client.post("/api/v1/orders", json=_order_payload())
        assert success.status_code == 201

        db.fail_orders = True
        failure = client.post("/api/v1/orders", json=_order_payload())
        assert failure.status_code == 400
        db.fail_orders = False

        idem_payload = {
            "customer_id": 1,
            "status": "PENDING",
            "order_ts": "2026-01-01T00:00:00+00:00",
            "items": [{"product_id": 1, "quantity": 1, "unit_price": 5.0}],
        }
        replay = client.post(
            "/api/v1/orders",
            json=idem_payload,
            headers={"Idempotency-Key": "idem-1"},
        )
        assert replay.status_code == 201
        replay2 = client.post(
            "/api/v1/orders",
            json=idem_payload,
            headers={"Idempotency-Key": "idem-1"},
        )
        assert replay2.status_code == 201
        conflict = client.post(
            "/api/v1/orders",
            json={**idem_payload, "customer_id": 9},
            headers={"Idempotency-Key": "idem-1"},
        )
        assert conflict.status_code == 409

    outcomes = {(e["event_type"], e["outcome"]) for e in db.mutation_audit_events}
    assert ("order_create", "allow") in outcomes
    assert ("order_create", "deny") in outcomes
    assert ("idempotency_replay", "allow") in outcomes
    assert ("idempotency_conflict", "deny") in outcomes
    required_fields = {
        "event_id",
        "event_type",
        "actor_type",
        "actor_id",
        "route",
        "method",
        "request_id",
        "outcome",
    }
    assert required_fields.issubset(db.mutation_audit_events[0].keys())

    idem_events = [
        e
        for e in db.mutation_audit_events
        if e["event_type"] in {"idempotency_replay", "idempotency_conflict"}
    ]
    assert idem_events
    assert all(e["request_id"] == "req-order-1" for e in idem_events)


def test_inventory_mutation_audit_success_failure(app_factory, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "false")
    db = _AuditDb()
    app, _ = app_factory(api_key="k2", db_override=db)
    payload = {
        "product_id": 1,
        "movement_ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "delta_qty": 2,
        "reason": "ADJUSTMENT",
    }

    with TestClient(app, headers={"X-API-Key": "k2"}) as client:
        success = client.post("/api/v1/inventory/movements", json=payload)
        assert success.status_code == 201
        db.fail_inventory = True
        failure = client.post("/api/v1/inventory/movements", json=payload)
        assert failure.status_code == 400

    outcomes = {(e["event_type"], e["outcome"]) for e in db.mutation_audit_events}
    assert ("inventory_movement", "allow") in outcomes
    assert ("inventory_movement", "deny") in outcomes


def test_write_routes_require_idempotency_key_when_enforced(app_factory, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    db = _AuditDb()
    app, _ = app_factory(api_key="k3", db_override=db)

    order_payload = _order_payload()
    movement_payload = {
        "product_id": 1,
        "movement_ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "delta_qty": 2,
        "reason": "ADJUSTMENT",
    }

    with TestClient(app, headers={"X-API-Key": "k3"}) as client:
        missing_order = client.post("/api/v1/orders", json=order_payload)
        blank_order = client.post(
            "/api/v1/orders",
            json=order_payload,
            headers={"Idempotency-Key": "   "},
        )
        missing_inventory = client.post(
            "/api/v1/inventory/movements", json=movement_payload
        )

    assert missing_order.status_code == 400
    assert (
        missing_order.json()["detail"]["message"]
        == "Idempotency-Key header is required."
    )
    assert blank_order.status_code == 400
    assert (
        blank_order.json()["detail"]["message"]
        == "Idempotency-Key header must not be empty."
    )
    assert missing_inventory.status_code == 400
    assert (
        missing_inventory.json()["detail"]["message"]
        == "Idempotency-Key header is required."
    )
