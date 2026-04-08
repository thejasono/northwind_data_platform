from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

WRITE_CASES = [
    (
        "/api/v1/orders",
        {
            "customer_id": 1001,
            "status": "PENDING",
            "order_ts": "2025-01-01T00:00:00Z",
            "items": [{"product_id": 1, "quantity": 1, "unit_price": 10.0}],
        },
    ),
    (
        "/api/v1/inventory/movements",
        {
            "product_id": 1,
            "movement_ts": "2025-01-01T00:00:00Z",
            "delta_qty": 3,
            "reason": "ADJUSTMENT",
        },
    ),
]


def test_write_routes_require_idempotency_when_enforced(app_factory, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    app, _ = app_factory(api_key="write-key")

    with TestClient(app, headers={"X-API-Key": "write-key"}) as client:
        for path, payload in WRITE_CASES:
            response = client.post(path, json=payload)
            assert response.status_code == 400


def test_write_routes_reject_blank_idempotency_key(app_factory, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    app, _ = app_factory(api_key="write-key")

    with TestClient(
        app,
        headers={"X-API-Key": "write-key", "Idempotency-Key": "   "},
    ) as client:
        for path, payload in WRITE_CASES:
            response = client.post(path, json=payload)
            assert response.status_code == 400


def test_write_routes_replay_and_conflict_behavior(app_factory, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    app, _ = app_factory(api_key="write-key")

    with TestClient(
        app,
        headers={"X-API-Key": "write-key", "Idempotency-Key": "idem-1"},
    ) as client:
        for path, payload in WRITE_CASES:
            first = client.post(path, json=payload)
            replay = client.post(path, json=payload)
            if "reason" in payload:
                conflict_payload = {**payload, "reason": "ORDER_SHIPMENT"}
            else:
                conflict_payload = {
                    **payload,
                    "items": [{"product_id": 1, "quantity": 2, "unit_price": 10.0}],
                }
            conflict = client.post(path, json=conflict_payload)

            assert first.status_code == 201
            assert replay.status_code == 201
            assert conflict.status_code == 409
            assert replay.json() == first.json()


def test_patch_orders_does_not_require_idempotency_key(app_factory, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")

    class PatchDb:
        def __init__(self):
            now = datetime(2026, 1, 1, tzinfo=timezone.utc)
            self.order = SimpleNamespace(
                order_id=1,
                customer_id=1001,
                status="PENDING",
                order_ts=now,
                created_at=now,
                updated_at=now,
                version=1,
                items=[
                    SimpleNamespace(
                        order_item_id=1,
                        product_id=1,
                        quantity=1,
                        unit_price=10.0,
                        extended_price=10.0,
                    )
                ],
            )

        def _get_pool(self):
            return self

        def check(self):
            return None

        def run_migrations(self, *args, **kwargs):
            return None

        def close(self):
            return None

        def append_business_mutation_audit_event(self, **kwargs):
            return None

        def get_order(self, order_id, *, auth_context=None):
            assert order_id == 1
            return self.order

        def update_order_status(self, *, order_id, new_status, expected_version, current_order):
            assert order_id == 1
            assert expected_version == current_order.version
            self.order = SimpleNamespace(
                order_id=current_order.order_id,
                customer_id=current_order.customer_id,
                status=new_status,
                order_ts=current_order.order_ts,
                created_at=current_order.created_at,
                updated_at=datetime(2026, 1, 1, 0, 0, 1, tzinfo=timezone.utc),
                version=current_order.version + 1,
                items=current_order.items,
            )
            return self.order, current_order.version

    app, _ = app_factory(api_key="write-key", db_override=PatchDb())

    with TestClient(app, headers={"X-API-Key": "write-key"}) as client:
        fetched = client.get("/api/v1/orders/1")
        assert fetched.status_code == 200
        etag = fetched.headers["etag"]

        patched = client.patch(
            "/api/v1/orders/1",
            headers={"If-Match": etag},
            json={"status": "PAID"},
        )
        assert patched.status_code == 200
        assert patched.json()["status"] == "PAID"
