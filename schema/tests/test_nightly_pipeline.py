import os
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import psycopg2
import pytest
from psycopg2 import OperationalError

from schema.nightly_pipeline import NightlyPipeline, SourceTableConfig
from schema.nightly_pipeline import _json_default

BASE_DSN = os.getenv(
    "TEST_DATABASE_URL",
    os.getenv(
        "DATABASE_URL",
        "postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/northwind",
    ),
)


def _connect_or_skip():
    try:
        return psycopg2.connect(BASE_DSN)
    except OperationalError:
        pytest.skip(
            "requires local Postgres service (set TEST_DATABASE_URL or DATABASE_URL)"
        )


def _unique_schema(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:8]}"


def _create_source_table(conn, schema: str) -> None:
    with conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema};")
        cur.execute(
            f"""
            CREATE TABLE {schema}.orders (
                order_id SERIAL PRIMARY KEY,
                status TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL,
                payload TEXT NOT NULL
            );
            """
        )
    conn.commit()


class StubDbtRunner:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.run_called = False
        self.test_called = False

    def run(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        self.run_called = True
        if self.fail:
            raise RuntimeError("dbt run failed")

    def test(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        self.test_called = True
        if self.fail:
            raise RuntimeError("dbt test failed")


@pytest.fixture
def pipeline_env():
    conn = _connect_or_skip()
    source_schema = _unique_schema("src")
    raw_schema = _unique_schema("raw")
    _create_source_table(conn, source_schema)
    try:
        yield conn, source_schema, raw_schema
    finally:
        with conn.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {raw_schema} CASCADE;")
            cur.execute(f"DROP SCHEMA IF EXISTS {source_schema} CASCADE;")
        conn.commit()
        conn.close()


def test_pipeline_run_and_idempotency(pipeline_env):
    conn, source_schema, raw_schema = pipeline_env
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO {source_schema}.orders (status, updated_at, payload) VALUES (%s, %s, %s);",
            [
                ("PENDING", now - timedelta(minutes=10), "one"),
                ("PAID", now - timedelta(minutes=5), "two"),
            ],
        )
    conn.commit()

    runner = StubDbtRunner()
    pipeline = NightlyPipeline(
        conn,
        [
            SourceTableConfig(
                source_table=f"{source_schema}.orders",
                raw_table=f"{raw_schema}.orders",
                columns=("order_id", "status", "payload", "updated_at"),
                updated_at_column="updated_at",
                primary_key=("order_id",),
            )
        ],
        raw_schema=raw_schema,
        watermark_schema=raw_schema,
        dbt_runner=runner,
    )

    run_id = "run-1"
    result = pipeline.run(run_id=run_id, run_date=date.today())
    assert result.status == "SUCCESS"
    assert runner.run_called and runner.test_called
    assert result.rows_loaded[f"{raw_schema}.orders"] == 2
    assert result.row_counts == result.rows_loaded
    assert result.run_duration_ms is not None

    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {raw_schema}.orders;")
        assert cur.fetchone()[0] == 2
        cur.execute(
            f"SELECT row_counts, run_duration_ms FROM {raw_schema}.pipeline_runs WHERE run_id = %s;",
            (run_id,),
        )
        stored_counts, duration = cur.fetchone()
        assert stored_counts[f"{raw_schema}.orders"] == 2
        assert duration > 0
        cur.execute(
            f"SELECT source_table FROM {raw_schema}.pipeline_state WHERE source_table = %s;",
            (f"{source_schema}.orders",),
        )
        assert cur.fetchone() == (f"{source_schema}.orders",)

    skipped = pipeline.run(run_id=run_id, run_date=date.today())
    assert skipped.skipped
    assert skipped.rows_loaded[f"{raw_schema}.orders"] == 2


def test_pipeline_loads_datetime_payload_values(pipeline_env):
    conn, source_schema, raw_schema = pipeline_env
    now = datetime.now(timezone.utc)
    created_at = now - timedelta(days=2)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {source_schema}.orders (status, created_at, updated_at, payload) VALUES (%s, %s, %s, %s);",
            ("PENDING", created_at, now, "datetime-payload"),
        )
    conn.commit()

    pipeline = NightlyPipeline(
        conn,
        [
            SourceTableConfig(
                source_table=f"{source_schema}.orders",
                raw_table=f"{raw_schema}.orders",
                columns=("order_id", "status", "payload", "created_at", "updated_at"),
                updated_at_column="updated_at",
                primary_key=("order_id",),
            )
        ],
        raw_schema=raw_schema,
        watermark_schema=raw_schema,
        dbt_runner=StubDbtRunner(),
    )

    result = pipeline.run(run_id="run-datetime-payload", run_date=date.today())
    assert result.status == "SUCCESS"
    assert result.rows_loaded[f"{raw_schema}.orders"] == 1

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT payload FROM {raw_schema}.orders WHERE run_id = %s;",
            ("run-datetime-payload",),
        )
        payload = cur.fetchone()[0]

    assert payload["created_at"] == created_at.isoformat()
    assert payload["updated_at"] == now.isoformat()


def test_json_default_serializes_decimal():
    assert _json_default(Decimal("19.99")) == "19.99"
    assert _json_default(date(2024, 1, 2)) == "2024-01-02"
    assert _json_default(datetime(2024, 1, 2, tzinfo=timezone.utc)) == "2024-01-02T00:00:00+00:00"


def test_pipeline_loads_decimal_payload_values(pipeline_env):
    conn, source_schema, raw_schema = pipeline_env
    now = datetime.now(timezone.utc)

    with conn.cursor() as cur:
        cur.execute(
            f"ALTER TABLE {source_schema}.orders ADD COLUMN amount NUMERIC(12,2) NOT NULL DEFAULT 0;"
        )
        cur.execute(
            f"INSERT INTO {source_schema}.orders (status, amount, updated_at, payload) VALUES (%s, %s, %s, %s);",
            ("PAID", Decimal("42.75"), now, "decimal-payload"),
        )
    conn.commit()

    pipeline = NightlyPipeline(
        conn,
        [
            SourceTableConfig(
                source_table=f"{source_schema}.orders",
                raw_table=f"{raw_schema}.orders",
                columns=("order_id", "status", "amount", "payload", "updated_at"),
                updated_at_column="updated_at",
                primary_key=("order_id",),
            )
        ],
        raw_schema=raw_schema,
        watermark_schema=raw_schema,
        dbt_runner=StubDbtRunner(),
    )

    result = pipeline.run(run_id="run-decimal-payload", run_date=date.today())
    assert result.status == "SUCCESS"
    assert result.rows_loaded[f"{raw_schema}.orders"] == 1

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT payload FROM {raw_schema}.orders WHERE run_id = %s;",
            ("run-decimal-payload",),
        )
        payload = cur.fetchone()[0]

    assert payload["payload"] == "decimal-payload"
    assert payload["amount"] == "42.75"
    assert isinstance(payload["amount"], str)


def test_pipeline_records_failures(pipeline_env):
    conn, source_schema, raw_schema = pipeline_env
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {source_schema}.orders (status, updated_at, payload) VALUES (%s, %s, %s);",
            ("PENDING", now, "payload"),
        )
    conn.commit()

    runner = StubDbtRunner(fail=True)
    pipeline = NightlyPipeline(
        conn,
        [
            SourceTableConfig(
                source_table=f"{source_schema}.orders",
                raw_table=f"{raw_schema}.orders",
                columns=("order_id", "status", "payload", "updated_at"),
                primary_key=("order_id",),
            )
        ],
        raw_schema=raw_schema,
        watermark_schema=raw_schema,
        dbt_runner=runner,
    )

    with pytest.raises(RuntimeError):
        pipeline.run(run_id="fail-run", run_date=date.today())

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT status, dbt_status FROM {raw_schema}.pipeline_runs WHERE run_id = %s;",
            ("fail-run",),
        )
        status, dbt_status = cur.fetchone()
        assert status == "FAILED"
        assert dbt_status == "FAILED"


def test_pipeline_pages_through_tied_updated_at(pipeline_env):
    conn, source_schema, raw_schema = pipeline_env
    tied_ts = datetime(2024, 1, 1, tzinfo=timezone.utc)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO {source_schema}.orders (status, updated_at, payload) VALUES (%s, %s, %s);",
            [("PENDING", tied_ts, f"payload-{i}") for i in range(5)],
        )
    conn.commit()

    runner = StubDbtRunner()
    source = SourceTableConfig(
        source_table=f"{source_schema}.orders",
        raw_table=f"{raw_schema}.orders",
        columns=("order_id", "status", "payload", "updated_at"),
        updated_at_column="updated_at",
        primary_key=("order_id",),
        fetch_limit=2,
    )
    pipeline = NightlyPipeline(
        conn,
        [source],
        raw_schema=raw_schema,
        watermark_schema=raw_schema,
        dbt_runner=runner,
    )

    first_run = pipeline.run(run_id="run-tie-1", run_date=date.today())
    assert first_run.rows_loaded[f"{raw_schema}.orders"] == 5

    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {raw_schema}.orders;")
        assert cur.fetchone()[0] == 5

    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO {source_schema}.orders (status, updated_at, payload) VALUES (%s, %s, %s);",
            [("PENDING", tied_ts, f"payload-new-{i}") for i in range(2)],
        )
    conn.commit()

    second_run = pipeline.run(run_id="run-tie-2", run_date=date.today())
    assert second_run.rows_loaded[f"{raw_schema}.orders"] == 2

    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {raw_schema}.orders;")
        assert cur.fetchone()[0] == 7


def test_pipeline_emits_phase_spans_for_extract_load_and_dbt(pipeline_env, monkeypatch):
    conn, source_schema, raw_schema = pipeline_env
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {source_schema}.orders (status, updated_at, payload) VALUES (%s, %s, %s);",
            ("PENDING", now, "span-payload"),
        )
    conn.commit()

    spans: list[dict[str, object]] = []

    class _Span:
        def __init__(self, name: str):
            self.name = name
            self.attributes: dict[str, object] = {}

        def __enter__(self):
            spans.append({"name": self.name, "attributes": self.attributes})
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def set_attribute(self, key: str, value: object) -> None:
            self.attributes[key] = value

    class _Tracer:
        def start_as_current_span(self, name: str):
            return _Span(name)

    from schema import nightly_pipeline as nightly_pipeline_module

    monkeypatch.setattr(nightly_pipeline_module, "_get_pipeline_tracer", lambda: _Tracer())

    pipeline = NightlyPipeline(
        conn,
        [
            SourceTableConfig(
                source_table=f"{source_schema}.orders",
                raw_table=f"{raw_schema}.orders",
                columns=("order_id", "status", "payload", "updated_at"),
                updated_at_column="updated_at",
                primary_key=("order_id",),
            )
        ],
        raw_schema=raw_schema,
        watermark_schema=raw_schema,
        dbt_runner=StubDbtRunner(),
    )

    result = pipeline.run(run_id="run-span-phases", run_date=date.today())
    assert result.status == "SUCCESS"

    span_by_name = {entry["name"]: entry["attributes"] for entry in spans}
    assert span_by_name["nightly_pipeline.extract_load_source"]["source_table"] == (
        f"{source_schema}.orders"
    )
    assert span_by_name["nightly_pipeline.extract_load_source"]["raw_table"] == (
        f"{raw_schema}.orders"
    )
    assert span_by_name["nightly_pipeline.extract_load_source"]["status"] == "success"
    assert span_by_name["nightly_pipeline.dbt.run"]["status"] == "success"
    assert span_by_name["nightly_pipeline.dbt.test"]["status"] == "success"
