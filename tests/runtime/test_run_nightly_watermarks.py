import uuid
from datetime import datetime, timezone

from psycopg2 import sql

from schema.nightly_pipeline import SourceTableConfig
from scripts.pipeline.run_nightly import _apply_watermark_override, _collect_watermarks


def test_collect_watermarks_uses_canonical_pipeline_state_columns(db_connection):
    raw_schema = f"raw_test_{uuid.uuid4().hex[:8]}"
    source_table = "app.customers"

    with db_connection.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE SCHEMA IF NOT EXISTS {schema};
                CREATE TABLE {schema}.pipeline_state (
                    source_table TEXT PRIMARY KEY,
                    watermark TIMESTAMPTZ NOT NULL,
                    last_pk TEXT,
                    last_run_id TEXT,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                """
            ).format(schema=sql.Identifier(raw_schema))
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {schema}.pipeline_state (source_table, watermark, last_pk, last_run_id)
                VALUES (%s, %s, %s, %s);
                """
            ).format(schema=sql.Identifier(raw_schema)),
            (
                source_table,
                datetime(2024, 1, 1, tzinfo=timezone.utc),
                '[10, "A"]',
                "run-1",
            ),
        )

    snapshot = _collect_watermarks(
        db_connection,
        [
            SourceTableConfig(
                source_table=source_table,
                raw_table=f"{raw_schema}.customers",
                columns=("id",),
            )
        ],
        raw_schema,
    )

    assert snapshot[source_table]["watermark"] == "2024-01-01T00:00:00+00:00"
    assert snapshot[source_table]["last_pk"] == [10, "A"]


def test_collect_watermarks_normalizes_missing_or_invalid_last_pk(db_connection):
    raw_schema = f"raw_test_{uuid.uuid4().hex[:8]}"
    first_source = "app.orders"
    second_source = "app.order_items"

    with db_connection.cursor() as cur:
        cur.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {schema};").format(
                schema=sql.Identifier(raw_schema)
            )
        )
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {schema}.pipeline_state (
                    source_table TEXT PRIMARY KEY,
                    watermark TIMESTAMPTZ NOT NULL,
                    last_pk TEXT,
                    last_run_id TEXT,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                """
            ).format(schema=sql.Identifier(raw_schema))
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {schema}.pipeline_state (source_table, watermark, last_pk)
                VALUES (%s, now(), %s), (%s, now(), %s);
                """
            ).format(schema=sql.Identifier(raw_schema)),
            (first_source, None, second_source, "not-json"),
        )

    snapshot = _collect_watermarks(
        db_connection,
        [
            SourceTableConfig(
                source_table=first_source,
                raw_table=f"{raw_schema}.orders",
                columns=("id",),
            ),
            SourceTableConfig(
                source_table=second_source,
                raw_table=f"{raw_schema}.order_items",
                columns=("id",),
            ),
        ],
        raw_schema,
    )

    assert snapshot[first_source]["last_pk"] == []
    assert snapshot[second_source]["last_pk"] == []


def test_apply_watermark_override_scopes_to_selected_sources(db_connection):
    raw_schema = f"raw_test_{uuid.uuid4().hex[:8]}"
    first_source = "app.customers"
    second_source = "app.orders"
    override_start = datetime(2024, 1, 7, tzinfo=timezone.utc)

    with db_connection.cursor() as cur:
        cur.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {schema};").format(
                schema=sql.Identifier(raw_schema)
            )
        )
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {schema}.pipeline_state (
                    source_table TEXT PRIMARY KEY,
                    watermark TIMESTAMPTZ NOT NULL,
                    last_pk TEXT,
                    last_run_id TEXT,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                """
            ).format(schema=sql.Identifier(raw_schema))
        )
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {schema}.pipeline_state (source_table, watermark, last_pk, last_run_id)
                VALUES (%s, %s, %s, %s), (%s, %s, %s, %s);
                """
            ).format(schema=sql.Identifier(raw_schema)),
            (
                first_source,
                datetime(2024, 1, 1, tzinfo=timezone.utc),
                '[1]',
                "run-1",
                second_source,
                datetime(2024, 1, 2, tzinfo=timezone.utc),
                '[2]',
                "run-2",
            ),
        )

    _apply_watermark_override(
        db_connection,
        raw_schema=raw_schema,
        source_tables=[first_source],
        override_start=override_start,
    )

    snapshot = _collect_watermarks(
        db_connection,
        [
            SourceTableConfig(
                source_table=first_source,
                raw_table=f"{raw_schema}.customers",
                columns=("id",),
            ),
            SourceTableConfig(
                source_table=second_source,
                raw_table=f"{raw_schema}.orders",
                columns=("id",),
            ),
        ],
        raw_schema,
    )

    assert snapshot[first_source]["watermark"] == "2024-01-07T00:00:00+00:00"
    assert snapshot[first_source]["last_pk"] == []
    assert snapshot[second_source]["watermark"] == "2024-01-02T00:00:00+00:00"
    assert snapshot[second_source]["last_pk"] == [2]
