import os
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import psycopg2
import pytest
from psycopg2 import OperationalError

from schema import change_capture as cc

BASE_DSN = os.getenv(
    "TEST_DATABASE_URL",
    os.getenv(
        "DATABASE_URL",
        "postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/northwind",
    ),
)


def _dsn_with_schema(schema_name: str) -> str:
    parsed = urlparse(BASE_DSN)
    query = dict(parse_qsl(parsed.query))
    query["options"] = f"-c search_path={schema_name}"
    return urlunparse(parsed._replace(query=urlencode(query)))


def _connect_or_skip(dsn: str):
    try:
        return psycopg2.connect(dsn)
    except OperationalError:
        pytest.skip(
            "requires local Postgres service (set TEST_DATABASE_URL or DATABASE_URL)"
        )


def _create_schema(schema_name: str) -> None:
    conn = _connect_or_skip(BASE_DSN)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_name};")
    conn.close()


def _drop_schema(schema_name: str) -> None:
    conn = psycopg2.connect(BASE_DSN)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE;")
    conn.close()


def _create_tables(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE orders (
                order_id SERIAL PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL
            );
            """
        )
    conn.commit()


@pytest.fixture
def schema_name():
    name = f"change_capture_{int(datetime.now(tz=timezone.utc).timestamp())}"
    _create_schema(name)
    try:
        yield name
    finally:
        _drop_schema(name)


@pytest.fixture
def conn(schema_name):
    dsn = _dsn_with_schema(schema_name)
    connection = _connect_or_skip(dsn)
    _create_tables(connection)
    try:
        yield connection
    finally:
        connection.close()


def test_watermark_table_round_trip(conn):
    store = cc.WatermarkStore(conn)
    store.ensure_table()

    assert store.get_watermark("orders") == cc.DEFAULT_WATERMARK

    new_wm = datetime(2023, 1, 1, tzinfo=timezone.utc)
    store.update_watermark("orders", new_wm, run_id="run-1")

    assert store.get_watermark("orders") == new_wm
    records = store.load_all()
    assert records == [
        cc.WatermarkRecord(
            source_table="orders",
            watermark=new_wm,
            last_pk=None,
            last_run_id="run-1",
            updated_at=records[0].updated_at,  # preserve actual updated_at value
        )
    ]


def test_fetch_changes_returns_rows_after_watermark(conn):
    base_ts = datetime(2023, 1, 2, 12, 0, tzinfo=timezone.utc)
    rows = [
        ("early", base_ts - timedelta(hours=2)),
        ("just_after", base_ts + timedelta(minutes=1)),
        ("latest", base_ts + timedelta(hours=1)),
    ]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO orders (payload, updated_at) VALUES (%s, %s);",
            rows,
        )
    conn.commit()

    changes = cc.fetch_changes(
        conn,
        "orders",
        watermark=base_ts,
        columns=("order_id", "payload", "updated_at"),
        primary_key=("order_id",),
        limit=10,
    )

    payloads = [row["payload"] for row in changes]
    assert payloads == ["just_after", "latest"]
    assert changes[0]["updated_at"] == base_ts + timedelta(minutes=1)
    assert changes[-1]["updated_at"] == base_ts + timedelta(hours=1)

    store = cc.WatermarkStore(conn)
    store.ensure_table()
    store.update_watermark(
        "orders",
        changes[-1]["updated_at"],
        run_id="run-2",
        last_pk=(changes[-1]["order_id"],),
    )
    assert store.get_watermark("orders") == base_ts + timedelta(hours=1)


def test_fetch_changes_pages_through_tied_timestamps(conn):
    base_ts = datetime(2024, 1, 1, tzinfo=timezone.utc)
    rows = [(f"payload-{i}", base_ts) for i in range(6)]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO orders (payload, updated_at) VALUES (%s, %s);", rows
        )
    conn.commit()

    changes = cc.fetch_changes(
        conn,
        "orders",
        watermark=cc.DEFAULT_WATERMARK,
        columns=("order_id", "payload", "updated_at"),
        primary_key=("order_id",),
        limit=2,
    )

    assert [row["order_id"] for row in changes] == [1, 2, 3, 4, 5, 6]

    store = cc.WatermarkStore(conn)
    store.ensure_table()
    last_row = changes[-1]
    store.update_watermark(
        "orders",
        last_row["updated_at"],
        run_id="run-paged",
        last_pk=(last_row["order_id"],),
    )

    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO orders (payload, updated_at) VALUES (%s, %s);",
            [(f"payload-new-{i}", base_ts) for i in range(6, 9)],
        )
    conn.commit()

    wm, last_pk = store.get_watermark_cursor("orders")
    new_changes = cc.fetch_changes(
        conn,
        "orders",
        watermark=wm,
        last_pk=last_pk,
        columns=("order_id", "payload", "updated_at"),
        primary_key=("order_id",),
        limit=2,
    )
    assert [row["order_id"] for row in new_changes] == [7, 8, 9]


def test_fetch_changes_adds_updated_at_when_columns_omitted(conn):
    base_ts = datetime(2023, 2, 1, 10, 0, tzinfo=timezone.utc)
    rows = [
        ("alpha", base_ts - timedelta(minutes=5)),
        ("beta", base_ts + timedelta(minutes=5)),
    ]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO orders (payload, updated_at) VALUES (%s, %s);",
            rows,
        )
    conn.commit()

    changes = cc.fetch_changes(
        conn,
        "orders",
        watermark=base_ts - timedelta(minutes=10),
        columns=("order_id", "payload"),
        primary_key=("order_id",),
        limit=10,
    )

    assert [row["payload"] for row in changes] == ["alpha", "beta"]
    assert all("updated_at" in row for row in changes)


def test_get_watermark_cursor_treats_empty_last_pk_json_as_none(conn):
    store = cc.WatermarkStore(conn)
    store.ensure_table()

    wm = datetime(2024, 1, 1, tzinfo=timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO pipeline_state (source_table, watermark, last_pk, last_run_id)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (source_table)
            DO UPDATE SET watermark = EXCLUDED.watermark, last_pk = EXCLUDED.last_pk, last_run_id = EXCLUDED.last_run_id, updated_at = now();
            """,
            ("orders", wm, "[]", "run-legacy"),
        )
    conn.commit()

    loaded_wm, loaded_last_pk = store.get_watermark_cursor("orders")
    assert loaded_wm == wm
    assert loaded_last_pk is None

    changes = cc.fetch_changes(
        conn,
        "orders",
        watermark=loaded_wm,
        last_pk=loaded_last_pk,
        columns=("order_id", "payload", "updated_at"),
        primary_key=("order_id",),
        limit=10,
    )
    assert changes == []
