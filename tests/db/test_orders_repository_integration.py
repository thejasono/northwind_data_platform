import contextlib
import datetime as dt
import time
from typing import List

import psycopg2

import pytest
from fastapi import HTTPException
from psycopg2 import errors

from app.auth.models import AuthContext
from app.db import OrderRecord, PostgresDatabase

TEST_CUSTOMER_ID = 98765


@pytest.fixture
def db_instance(seeded_app_db):
    instance = PostgresDatabase(
        seeded_app_db,
        raw_schema="raw",
        analytics_schema="analytics",
        pool_min=1,
        pool_max=1,
    )
    yield instance
    with psycopg2.connect(seeded_app_db) as conn, conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM app.order_items WHERE order_id IN (
                SELECT order_id FROM app.orders WHERE customer_id = %s
            );
            """,
            (TEST_CUSTOMER_ID,),
        )
        cur.execute(
            "DELETE FROM app.orders WHERE customer_id = %s;", (TEST_CUSTOMER_ID,)
        )
        cur.execute(
            "DELETE FROM app.inventory_movements WHERE product_id = %s;",
            (TEST_CUSTOMER_ID,),
        )


@pytest.fixture
def privileged_auth_context() -> AuthContext:
    return AuthContext(
        principal_id="integration-test-admin",
        principal_type="api_key",
        role="admin",
        scopes={"read", "write"},
        allowed_customer_ids=None,
    )


def _create_orders(
    db_instance: PostgresDatabase, auth_context: AuthContext
) -> List[OrderRecord]:
    base_ts = dt.datetime.utcnow()
    return [
        db_instance.create_order(
            auth_context=auth_context,
            customer_id=TEST_CUSTOMER_ID,
            order_status="PENDING",
            order_ts=base_ts - dt.timedelta(days=2),
            items=[{"product_id": 1, "quantity": 1, "unit_price": 10}],
        ),
        db_instance.create_order(
            auth_context=auth_context,
            customer_id=TEST_CUSTOMER_ID,
            order_status="PAID",
            order_ts=base_ts - dt.timedelta(days=1),
            items=[{"product_id": 1, "quantity": 2, "unit_price": 5}],
        ),
        db_instance.create_order(
            auth_context=auth_context,
            customer_id=TEST_CUSTOMER_ID,
            order_status="PENDING",
            order_ts=base_ts,
            items=[{"product_id": 2, "quantity": 3, "unit_price": 3}],
        ),
    ]


def test_order_repository_validates_status_and_rolls_back(
    db_instance, privileged_auth_context
):
    with pytest.raises(HTTPException) as excinfo:
        db_instance.create_order(
            auth_context=privileged_auth_context,
            customer_id=TEST_CUSTOMER_ID,
            order_status="NOT_ALLOWED",
            order_ts=dt.datetime.utcnow(),
            items=[{"product_id": 1, "quantity": 1, "unit_price": 5}],
        )
    assert excinfo.value.status_code == 400

    with psycopg2.connect(db_instance.dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO app.customers (email) VALUES (%s) RETURNING customer_id;",
            (f"rollback-{time.time()}@example.com",),
        )
        customer_id = cur.fetchone()[0]

    try:
        with pytest.raises(errors.ForeignKeyViolation):
            db_instance.create_order(
                auth_context=privileged_auth_context,
                customer_id=customer_id,
                order_status="PAID",
                order_ts=dt.datetime.utcnow(),
                items=[{"product_id": 999999, "quantity": 1, "unit_price": 10}],
            )

        with psycopg2.connect(db_instance.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM app.orders WHERE customer_id = %s;",
                (customer_id,),
            )
            assert cur.fetchone()[0] == 0
    finally:
        with psycopg2.connect(db_instance.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM app.order_items WHERE order_id IN (SELECT order_id FROM app.orders WHERE customer_id = %s);",
                (customer_id,),
            )
            cur.execute(
                "DELETE FROM app.orders WHERE customer_id = %s;", (customer_id,)
            )
            cur.execute(
                "DELETE FROM app.customers WHERE customer_id = %s;", (customer_id,)
            )


def test_order_repository_filters_orders_and_preserves_deterministic_tie_breaks(
    db_instance, privileged_auth_context
):
    orders = _create_orders(db_instance, privileged_auth_context)

    filtered, filtered_total, _, _ = db_instance.list_orders_keyset(
        limit=10,
        offset=0,
        customer_id=TEST_CUSTOMER_ID,
        status="PAID",
        date_from=None,
        date_to=None,
        sort="order_ts",
        cursor=None,
        auth_context=privileged_auth_context,
    )
    assert len(filtered) == 1
    assert filtered_total == 1
    assert filtered[0].order_id == orders[1].order_id

    paged, paged_total, _, _ = db_instance.list_orders_keyset(
        limit=2,
        offset=1,
        customer_id=TEST_CUSTOMER_ID,
        status=None,
        date_from=None,
        date_to=None,
        sort="order_ts desc",
        cursor=None,
        auth_context=privileged_auth_context,
    )
    assert paged_total == 3
    assert [order.order_id for order in paged] == [
        orders[1].order_id,
        orders[0].order_id,
    ]

    base_ts = dt.datetime.utcnow()
    first = db_instance.create_order(
        auth_context=privileged_auth_context,
        customer_id=TEST_CUSTOMER_ID,
        order_status="PENDING",
        order_ts=base_ts,
        items=[{"product_id": 1, "quantity": 1, "unit_price": 10}],
    )
    second = db_instance.create_order(
        auth_context=privileged_auth_context,
        customer_id=TEST_CUSTOMER_ID,
        order_status="PENDING",
        order_ts=base_ts,
        items=[{"product_id": 1, "quantity": 2, "unit_price": 15}],
    )
    ordered, _, _, _ = db_instance.list_orders_keyset(
        limit=20,
        offset=0,
        customer_id=TEST_CUSTOMER_ID,
        status=None,
        date_from=None,
        date_to=None,
        sort="order_ts",
        cursor=None,
        auth_context=privileged_auth_context,
    )
    matching_ids = [
        o.order_id for o in ordered if o.order_id in {first.order_id, second.order_id}
    ]
    assert matching_ids == [first.order_id, second.order_id]


def test_inventory_repository_behaviors_and_non_retrying_order_creation(
    monkeypatch, db_instance, privileged_auth_context
):
    with pytest.raises(HTTPException) as excinfo:
        db_instance.add_inventory_movement(
            product_id=TEST_CUSTOMER_ID,
            movement_ts=dt.datetime.utcnow(),
            delta_qty=0,
            reason="TEST",
        )
    assert excinfo.value.status_code == 400

    real_connection = db_instance.core.connection
    attempts = {"count": 0}

    @contextlib.contextmanager
    def flaky_connection():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise errors.SerializationFailure("simulated serialization failure")
        with real_connection() as conn:
            yield conn

    monkeypatch.setattr(db_instance.core, "connection", flaky_connection)
    levels, total = db_instance.list_inventory_levels(
        limit=10_000,
        offset=0,
        auth_context=privileged_auth_context,
    )
    assert isinstance(levels, list)
    assert total >= len(levels)

    def _fail_if_called(_operation):
        raise AssertionError("create_order should not use retry wrapper")

    monkeypatch.setattr(db_instance.core, "_execute_with_retry", _fail_if_called)
    created = db_instance.create_order(
        auth_context=privileged_auth_context,
        customer_id=TEST_CUSTOMER_ID,
        order_status="PENDING",
        order_ts=dt.datetime.utcnow(),
        items=[{"product_id": 1, "quantity": 1, "unit_price": 10}],
    )
    assert created.order_id > 0
