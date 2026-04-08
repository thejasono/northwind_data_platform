from __future__ import annotations

import os
import subprocess
import sys
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

import psycopg2
import pytest

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PROJECT_DATABASE_NAME", "template_test_db")
os.environ.setdefault(
    "TEST_DATABASE_URL",
    "postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/"
    f"{os.environ['PROJECT_DATABASE_NAME']}",
)

TEST_DSN = os.getenv("TEST_DATABASE_URL", os.environ["TEST_DATABASE_URL"])
REV_0005 = "0005_retention_archive"


@pytest.fixture()
def isolated_database():
    parsed = urlparse(TEST_DSN)
    admin_db = (parsed.path or "/postgres").lstrip("/") or "postgres"
    temp_db_name = f"nw_mig_0005_{uuid.uuid4().hex[:8]}"
    admin_dsn = parsed._replace(path=f"/{admin_db}").geturl()
    temp_dsn = parsed._replace(path=f"/{temp_db_name}").geturl()

    try:
        with closing(psycopg2.connect(admin_dsn)) as admin_conn:
            admin_conn.autocommit = True
            with admin_conn.cursor() as cur:
                cur.execute(f'DROP DATABASE IF EXISTS "{temp_db_name}" WITH (FORCE);')
                cur.execute(f'CREATE DATABASE "{temp_db_name}";')
    except psycopg2.Error:
        pytest.skip("requires local Postgres with CREATE DATABASE privileges")

    try:
        yield temp_dsn
    finally:
        with closing(psycopg2.connect(admin_dsn)) as admin_conn:
            admin_conn.autocommit = True
            with admin_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = %s AND pid <> pg_backend_pid();
                    """,
                    (temp_db_name,),
                )
                cur.execute(f'DROP DATABASE IF EXISTS "{temp_db_name}" WITH (FORCE);')


def _run_alembic(command: str, revision: str, dsn: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = dsn

    parsed = urlparse(dsn)
    env["DB_HOST"] = parsed.hostname or "127.0.0.1"
    env["DB_PORT"] = str(parsed.port or 5432)
    env["DB_USER"] = parsed.username or "postgres"
    env["DB_PASSWORD"] = parsed.password or "postgres"
    env["DB_NAME"] = (parsed.path or "/postgres").lstrip("/")

    subprocess.run(
        [sys.executable, "-m", "alembic", command, revision],
        check=True,
        cwd=ROOT,
        env=env,
    )


def _seed_legacy_orders(dsn: str) -> None:
    with closing(psycopg2.connect(dsn)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS raw.orders;")
            cur.execute(
                """
                CREATE TABLE raw.orders (
                    run_id TEXT NOT NULL,
                    run_date DATE NOT NULL,
                    source_pk_hash TEXT NOT NULL,
                    payload JSONB NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL,
                    loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY (run_id, source_pk_hash, run_date)
                );
                """
            )
            cur.execute(
                """
                INSERT INTO raw.orders
                    (run_id, run_date, source_pk_hash, payload, updated_at, loaded_at)
                VALUES
                    ('run-1', DATE '2024-01-15', 'pk-1', '{"id": 1}'::jsonb, now(), now()),
                    ('run-2', DATE '2024-04-01', 'pk-2', '{"id": 2}'::jsonb, now(), now());
                """
            )


def test_migration_0005_creates_partitioned_orders_and_archive_artifacts(isolated_database):
    _run_alembic("upgrade", "0004_permissions", isolated_database)
    _seed_legacy_orders(isolated_database)
    _run_alembic("upgrade", REV_0005, isolated_database)

    with closing(psycopg2.connect(isolated_database)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_partitioned_table p
                    JOIN pg_class c ON c.oid = p.partrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'raw' AND c.relname = 'orders'
                );
                """
            )
            assert cur.fetchone()[0] is True
            cur.execute("SELECT to_regclass('raw.orders_default');")
            assert cur.fetchone()[0] == "raw.orders_default"
            cur.execute("SELECT to_regclass('raw.orders_partitioned');")
            assert cur.fetchone()[0] is None
            cur.execute("SELECT to_regclass('raw.orders_legacy_tmp');")
            assert cur.fetchone()[0] is None
            cur.execute("SELECT COUNT(*) FROM raw.orders;")
            assert cur.fetchone()[0] == 2
            cur.execute("SELECT to_regclass('raw.pipeline_state_history');")
            assert cur.fetchone()[0] == "raw.pipeline_state_history"
            cur.execute("SELECT to_regnamespace('archive');")
            assert cur.fetchone()[0] == "archive"


def test_migration_0005_downgrade_to_0004_cleans_archive_artifacts(isolated_database):
    _run_alembic("upgrade", "0004_permissions", isolated_database)
    _seed_legacy_orders(isolated_database)

    _run_alembic("upgrade", REV_0005, isolated_database)
    _run_alembic("downgrade", "0004_permissions", isolated_database)

    with closing(psycopg2.connect(isolated_database)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_partitioned_table p
                    JOIN pg_class c ON c.oid = p.partrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'raw' AND c.relname = 'orders'
                );
                """
            )
            assert cur.fetchone()[0] is False
            cur.execute("SELECT COUNT(*) FROM raw.orders;")
            assert cur.fetchone()[0] == 2
            cur.execute("SELECT to_regclass('raw.pipeline_state_history');")
            assert cur.fetchone()[0] is None
            cur.execute("SELECT to_regnamespace('archive');")
            assert cur.fetchone()[0] is None
