from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from datetime import date, datetime, timezone
from urllib.parse import urlparse

import psycopg2
import pytest
from psycopg2 import sql


def _dbt_env(dsn: str) -> dict[str, str]:
    parsed = urlparse(dsn)
    env = os.environ.copy()
    env["DATABASE_URL"] = dsn
    env["DB_HOST"] = parsed.hostname or "localhost"
    env["DB_PORT"] = str(parsed.port or 5432)
    env["DB_USER"] = parsed.username or "postgres"
    env["DB_PASSWORD"] = parsed.password or "local-dev-postgres-password"
    env["DB_NAME"] = (parsed.path or "/postgres").lstrip("/")
    env["DBT_PROFILES_DIR"] = "."
    return env


def _run_dbt_stg_orders(dsn: str, vars_payload: dict[str, str]) -> None:
    command = [
        "dbt",
        "run",
        "--project-dir",
        ".",
        "--profiles-dir",
        ".",
        "--select",
        "stg_orders",
        "--vars",
        json.dumps(vars_payload),
    ]
    subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        env=_dbt_env(dsn),
    )


def test_stg_orders_range_mode_filters_by_event_time_not_ingestion_run_window(migrated_db):
    if not shutil.which("dbt"):
        pytest.skip("requires dbt CLI in PATH")

    raw_schema = f"raw_sel_{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)

    with psycopg2.connect(migrated_db) as conn:
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute(
                    sql.SQL("CREATE SCHEMA IF NOT EXISTS {};").format(
                        sql.Identifier(raw_schema)
                    )
                )
                cur.execute(
                    sql.SQL(
                        """
                        CREATE TABLE {}.pipeline_runs (
                            run_id TEXT PRIMARY KEY,
                            run_date DATE NOT NULL,
                            status TEXT NOT NULL,
                            dbt_status TEXT,
                            rows_loaded JSONB,
                            run_ts TIMESTAMPTZ,
                            finished_at TIMESTAMPTZ
                        );
                        """
                    ).format(sql.Identifier(raw_schema))
                )
                cur.execute(
                    sql.SQL(
                        """
                        CREATE TABLE {}.orders (
                            run_id TEXT NOT NULL,
                            run_date DATE NOT NULL,
                            source_pk_hash TEXT NOT NULL,
                            payload JSONB NOT NULL,
                            updated_at TIMESTAMPTZ NOT NULL,
                            loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                            PRIMARY KEY (run_id, source_pk_hash, run_date)
                        );
                        """
                    ).format(sql.Identifier(raw_schema))
                )
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {}.pipeline_runs (run_id, run_date, status, dbt_status, rows_loaded, run_ts, finished_at)
                        VALUES
                            ('run-a', DATE '2024-01-01', 'SUCCESS', 'SUCCESS', '{"raw.orders": 1}'::jsonb, %s, %s),
                            ('run-b', DATE '2024-01-02', 'SUCCESS', 'SUCCESS', '{"raw.orders": 1}'::jsonb, %s, %s),
                            ('run-c-late', DATE '2024-01-20', 'SUCCESS', 'SUCCESS', '{"raw.orders": 1}'::jsonb, %s, %s);
                        """
                    ).format(sql.Identifier(raw_schema)),
                    (now, now, now, now, now, now),
                )
                cur.execute(
                    sql.SQL(
                        """
                        INSERT INTO {}.orders (run_id, run_date, source_pk_hash, payload, updated_at, loaded_at)
                        VALUES
                            (
                                'run-a',
                                DATE '2024-01-01',
                                'order-101',
                                jsonb_build_object(
                                    'order_id', 101,
                                    'customer_id', 10,
                                    'status', 'PENDING',
                                    'order_ts', '2024-01-01T10:00:00Z',
                                    'created_at', '2024-01-01T10:00:00Z',
                                    'updated_at', '2024-01-01T10:00:00Z'
                                ),
                                '2024-01-01T10:00:00Z'::timestamptz,
                                '2024-01-01T11:00:00Z'::timestamptz
                            ),
                            (
                                'run-b',
                                DATE '2024-01-02',
                                'order-101',
                                jsonb_build_object(
                                    'order_id', 101,
                                    'customer_id', 10,
                                    'status', 'SHIPPED',
                                    'order_ts', '2024-01-05T10:00:00Z',
                                    'created_at', '2024-01-01T10:00:00Z',
                                    'updated_at', '2024-01-02T10:00:00Z'
                                ),
                                '2024-01-02T10:00:00Z'::timestamptz,
                                '2024-01-02T11:00:00Z'::timestamptz
                            ),
                            (
                                'run-c-late',
                                DATE '2024-01-20',
                                'order-202',
                                jsonb_build_object(
                                    'order_id', 202,
                                    'customer_id', 20,
                                    'status', 'PAID',
                                    'created_at', '2024-01-02T12:00:00Z',
                                    'updated_at', '2024-01-20T08:30:00Z'
                                ),
                                '2024-01-20T08:30:00Z'::timestamptz,
                                '2024-01-20T08:31:00Z'::timestamptz
                            );
                        """
                    ).format(sql.Identifier(raw_schema))
                )

            _run_dbt_stg_orders(
                migrated_db,
                {
                    "raw_schema": raw_schema,
                    "run_date": "2024-01-01",
                },
            )
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT order_id, status, order_date FROM analytics_analytics.stg_orders ORDER BY order_id"
                )
                single_mode_rows = cur.fetchall()

            _run_dbt_stg_orders(
                migrated_db,
                {
                    "raw_schema": raw_schema,
                    "dbt_run_selection_mode": "range",
                    "dbt_range_start_date": "2024-01-01",
                    "dbt_range_end_date": "2024-01-02",
                },
            )
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        order_id,
                        status,
                        order_date,
                        created_at::date
                    FROM analytics_analytics.stg_orders
                    ORDER BY order_id
                    """
                )
                range_mode_rows = cur.fetchall()

            assert single_mode_rows == [(101, "PENDING", date(2024, 1, 1))]
            assert range_mode_rows == [
                (101, "PENDING", date(2024, 1, 1), date(2024, 1, 1)),
                (202, "PAID", None, date(2024, 1, 2)),
            ]

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM analytics_analytics.stg_orders WHERE order_id = 101"
                )
                assert cur.fetchone()[0] == 1
                cur.execute(
                    "SELECT count(*) FROM analytics_analytics.stg_orders WHERE order_id = 202"
                )
                assert cur.fetchone()[0] == 1
        finally:
            with conn.cursor() as cur:
                cur.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                        sql.Identifier(raw_schema)
                    )
                )
