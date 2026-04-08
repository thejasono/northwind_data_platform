from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.core.enums import OrderStatus


def _make_order(*, status: OrderStatus, updated_at: dt.datetime) -> SimpleNamespace:
    item = SimpleNamespace(
        order_item_id=1,
        product_id=1,
        quantity=1,
        unit_price=10,
        extended_price=10,
    )
    return SimpleNamespace(
        order_id=1,
        customer_id=1,
        status=status,
        order_ts=updated_at,
        created_at=updated_at,
        updated_at=updated_at,
        version=1,
        items=[item],
    )


def test_patch_order_uses_prefetched_current_order_and_sets_etag(app_factory):
    class PatchDb:
        def __init__(self) -> None:
            self.order = _make_order(
                status=OrderStatus.PENDING,
                updated_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
            )
            self.received_current_order = None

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

        def get_order(self, order_id: int, *, auth_context=None):
            assert order_id == self.order.order_id
            return self.order

        def update_order_status(
            self,
            *,
            order_id: int,
            new_status: OrderStatus,
            expected_version: int,
            current_order,
        ):
            assert order_id == self.order.order_id
            assert current_order.order_id == self.order.order_id
            assert expected_version == current_order.version
            self.received_current_order = current_order
            self.order = _make_order(
                status=new_status,
                updated_at=current_order.updated_at + dt.timedelta(seconds=1),
            )
            self.order.version = current_order.version + 1
            return self.order, current_order.version

    db_override = PatchDb()
    app, _ = app_factory(api_key="patch-key", db_override=db_override)

    with TestClient(app, headers={"X-API-Key": "patch-key"}) as client:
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
        assert patched.headers.get("etag")
        assert db_override.received_current_order is not None
