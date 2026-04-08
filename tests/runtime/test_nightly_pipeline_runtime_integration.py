import shutil
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from psycopg2 import sql

from schema.change_capture import WatermarkStore, _identifier_from_name, _normalize_watermark
from schema.nightly_pipeline import NightlyPipeline, SourceTableConfig
from scripts.pipeline.run_nightly import LocalDbtRunner, build_sources


class CountingDbtRunner:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.run_calls = 0
        self.test_calls = 0

    def run(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        self.run_calls += 1
        if self.fail:
            raise RuntimeError("dbt run failed")

    def test(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        self.test_calls += 1
        if self.fail:
            raise RuntimeError("dbt tests failed")



def _cleanup_tables(conn, *, source_table: str, raw_schema: str) -> None:
    with conn.cursor() as cur:
        cur.execute(sql.SQL("DROP TABLE IF EXISTS {tbl} CASCADE;").format(tbl=_identifier_from_name(source_table)))
        cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {schema} CASCADE;").format(schema=sql.Identifier(raw_schema)))



def _create_source_with_rows(conn, table_name: str) -> tuple[datetime, datetime]:
    first = datetime.now(timezone.utc) - timedelta(days=1)
    second = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {tbl} (
                    id INT PRIMARY KEY,
                    name TEXT,
                    updated_at TIMESTAMPTZ NOT NULL
                );
                """
            ).format(tbl=_identifier_from_name(table_name))
        )
        cur.execute(
            sql.SQL("INSERT INTO {tbl} (id, name, updated_at) VALUES (%s, %s, %s), (%s, %s, %s);").format(tbl=_identifier_from_name(table_name)),
            (1, "first", first, 2, "second", second),
        )
    return first, second



def test_pipeline_updates_watermarks_and_is_idempotent(db_connection):
    raw_schema = f"raw_test_{uuid.uuid4().hex[:6]}"
    source_table = f"src_{uuid.uuid4().hex[:6]}"
    raw_table = f"{raw_schema}.raw_{uuid.uuid4().hex[:6]}"
    runner = CountingDbtRunner()
    try:
        _, second_ts = _create_source_with_rows(db_connection, source_table)
        pipeline = NightlyPipeline(
            db_connection,
            [SourceTableConfig(source_table=source_table, raw_table=raw_table, columns=["id", "name", "updated_at"])],
            raw_schema=raw_schema,
            dbt_runner=runner,
        )
        result = pipeline.run(run_id="run-1", run_date=date.today())
        assert result.status == "SUCCESS"
        assert result.skipped is False
        assert runner.run_calls == 1
        assert runner.test_calls == 1

        with db_connection.cursor() as cur:
            cur.execute(sql.SQL("SELECT count(*) FROM {tbl};").format(tbl=_identifier_from_name(raw_table)))
            assert cur.fetchone()[0] == 2

        wm_store = WatermarkStore(db_connection, schema=raw_schema)
        assert wm_store.get_watermark(source_table) == _normalize_watermark(second_ts)

        rerun = pipeline.run(run_id="run-1", run_date=date.today())
        assert rerun.skipped is True
        assert runner.run_calls == 1
        assert runner.test_calls == 1

        new_ts = datetime.now(timezone.utc) + timedelta(seconds=5)
        with db_connection.cursor() as cur:
            cur.execute(
                sql.SQL("INSERT INTO {tbl} (id, name, updated_at) VALUES (%s, %s, %s);").format(tbl=_identifier_from_name(source_table)),
                (3, "third", new_ts),
            )

        second_run = pipeline.run(run_id="run-2", run_date=date.today())
        assert second_run.rows_loaded[raw_table] == 1
        assert runner.run_calls == 2
        assert runner.test_calls == 2
        assert wm_store.get_watermark(source_table) == _normalize_watermark(new_ts)
    finally:
        _cleanup_tables(db_connection, source_table=source_table, raw_schema=raw_schema)



def test_pipeline_records_dbt_failures(db_connection):
    raw_schema = f"raw_test_{uuid.uuid4().hex[:6]}"
    source_table = f"src_{uuid.uuid4().hex[:6]}"
    raw_table = f"{raw_schema}.raw_{uuid.uuid4().hex[:6]}"
    runner = CountingDbtRunner(fail=True)
    run_id = f"run-fail-{uuid.uuid4().hex[:6]}"
    try:
        _create_source_with_rows(db_connection, source_table)
        pipeline = NightlyPipeline(
            db_connection,
            [SourceTableConfig(source_table=source_table, raw_table=raw_table, columns=["id", "name", "updated_at"])],
            raw_schema=raw_schema,
            dbt_runner=runner,
        )

        with pytest.raises(RuntimeError):
            pipeline.run(run_id=run_id, run_date=date.today())

        with db_connection.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT status, dbt_status, error, rows_loaded FROM {tbl} WHERE run_id = %s;"
                ).format(tbl=sql.Identifier(raw_schema, "pipeline_runs")),
                (run_id,),
            )
            row = cur.fetchone()

        assert row is not None
        status, dbt_status, error, rows_loaded = row
        assert status == "FAILED"
        assert dbt_status == "FAILED"
        assert "dbt" in error.lower()
        assert rows_loaded.get(raw_table) == 2
    finally:
        _cleanup_tables(db_connection, source_table=source_table, raw_schema=raw_schema)



def test_pipeline_runs_dbt_gate(db_connection):
    if shutil.which("dbt") is None:
        pytest.skip("requires dbt CLI in PATH")

    pipeline = NightlyPipeline(
        db_connection,
        build_sources("raw"),
        raw_schema="raw",
        watermark_schema="raw",
        dbt_runner=LocalDbtRunner(project_dir=".", profiles_dir="."),
    )

    result = pipeline.run(run_id=f"dbt-gate-{uuid.uuid4().hex[:8]}", run_date=date.today())
    assert result.status == "SUCCESS"
    assert result.dbt_status == "SUCCESS"



def test_pk_hash_avoids_delimiter_collisions():
    first_hash = NightlyPipeline._pk_hash({"pk_one": "alpha|beta", "pk_two": "gamma"}, ["pk_one", "pk_two"])
    second_hash = NightlyPipeline._pk_hash({"pk_one": "alpha", "pk_two": "beta|gamma"}, ["pk_one", "pk_two"])
    assert first_hash != second_hash



def test_local_dbt_runner_vars_include_raw_schema():
    runner = LocalDbtRunner(raw_schema="raw_custom")
    payload = runner._vars_payload(run_id="run-1", run_date=date(2024, 1, 2))
    payload["raw_schema"] = runner.raw_schema
    assert payload == {
        "dbt_run_selection_mode": "single",
        "run_id": "run-1",
        "run_date": "2024-01-02",
        "raw_schema": "raw_custom",
    }
