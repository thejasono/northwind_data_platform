import datetime as dt

import pytest

from app.core.enums import OrderStatus
from app.db import OrderRecord, PostgresDatabase
from app.db.models import OrderItemRecord


def _sample_order_record() -> OrderRecord:
    now = dt.datetime.now(dt.timezone.utc)
    return OrderRecord(
        order_id=1,
        customer_id=1,
        status=OrderStatus.PENDING,
        order_ts=now,
        created_at=now,
        updated_at=now,
        version=1,
        items=[
            OrderItemRecord(order_item_id=1, product_id=1, quantity=1, unit_price=10)
        ],
    )


def test_create_order_rejects_legacy_status_keyword() -> None:
    db_instance = PostgresDatabase(
        "postgresql://test:test@localhost:5432/not-used",
        raw_schema="raw",
        analytics_schema="analytics",
    )
    with pytest.raises(TypeError):
        db_instance.create_order(
            customer_id=1,
            status="PENDING",  # type: ignore[call-arg]
            order_ts=dt.datetime.now(dt.timezone.utc),
            items=[{"product_id": 1, "quantity": 1, "unit_price": 10}],
        )


def test_update_order_status_requires_current_order_argument() -> None:
    db_instance = PostgresDatabase(
        "postgresql://test:test@localhost:5432/not-used",
        raw_schema="raw",
        analytics_schema="analytics",
    )
    with pytest.raises(TypeError):
        db_instance.update_order_status(
            order_id=1,
            new_status=OrderStatus.PAID,
            expected_version=_sample_order_record().version,
        )  # type: ignore[call-arg]
