import uuid
from datetime import date, datetime, timezone

import pytest
from psycopg2 import sql

from schema.change_capture import _identifier_from_name
from schema.nightly_pipeline import NightlyPipeline, SourceTableConfig


class _StubDbtRunner:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def run(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        if self.fail:
            raise RuntimeError("dbt run failed")

    def test(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        if self.fail:
            raise RuntimeError("dbt tests failed")


def _create_source_table(conn, table_name: str) -> None:
    current = datetime.now(timezone.utc)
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
            sql.SQL(
                "INSERT INTO {tbl} (id, name, updated_at) VALUES (%s, %s, %s);"
            ).format(tbl=_identifier_from_name(table_name)),
            (1, "first", current),
        )


def _cleanup_pipeline_artifacts(
    conn, raw_table: str, source_table: str, run_id: str, raw_schema: str = "raw"
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("DELETE FROM {tbl} WHERE run_id = %s;").format(
                tbl=sql.Identifier(raw_schema, "pipeline_runs")
            ),
            (run_id,),
        )
        cur.execute(
            sql.SQL("DELETE FROM {tbl} WHERE source_table = %s;").format(
                tbl=sql.Identifier(raw_schema, "pipeline_state")
            ),
            (source_table,),
        )
        cur.execute(
            sql.SQL("DROP TABLE IF EXISTS {tbl} CASCADE;").format(
                tbl=_identifier_from_name(raw_table)
            )
        )
        cur.execute(
            sql.SQL("DROP TABLE IF EXISTS {tbl} CASCADE;").format(
                tbl=_identifier_from_name(source_table)
            )
        )
    conn.commit()


def test_pipeline_run_surfaces_in_api(seeded_client, db_connection):
    raw_schema = "raw"
    source_table = f"app.src_api_{uuid.uuid4().hex[:8]}"
    raw_table = f"{raw_schema}.raw_api_{uuid.uuid4().hex[:8]}"
    run_id = f"api-run-{uuid.uuid4().hex[:8]}"
    runner = _StubDbtRunner()

    try:
        _create_source_table(db_connection, source_table)
        pipeline = NightlyPipeline(
            db_connection,
            [
                SourceTableConfig(
                    source_table=source_table,
                    raw_table=raw_table,
                    columns=["id", "name", "updated_at"],
                )
            ],
            raw_schema=raw_schema,
            dbt_runner=runner,
        )

        result = pipeline.run(run_id=run_id, run_date=date.today())
        assert result.status == "SUCCESS"
        assert result.rows_loaded[raw_table] == 1

        with db_connection.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT count(*) FROM {tbl};").format(
                    tbl=_identifier_from_name(raw_table)
                )
            )
            assert cur.fetchone()[0] == 1

        resp = seeded_client.get("/api/v1/pipeline/runs", params={"limit": 50, "offset": 0})
        assert resp.status_code == 200
        runs = resp.json()["results"]
        matching = next((run for run in runs if run["run_id"] == run_id), None)
        assert matching is not None
        assert matching["status"] == "SUCCESS"
        assert matching["dbt_status"] == "SUCCESS"
        assert matching["rows_loaded"][raw_table] == 1
    finally:
        _cleanup_pipeline_artifacts(
            db_connection, raw_table, source_table, run_id, raw_schema=raw_schema
        )


def test_failed_pipeline_run_exposes_error_state(seeded_client, db_connection):
    raw_schema = "raw"
    source_table = f"app.src_api_fail_{uuid.uuid4().hex[:8]}"
    raw_table = f"{raw_schema}.raw_api_fail_{uuid.uuid4().hex[:8]}"
    run_id = f"api-run-fail-{uuid.uuid4().hex[:8]}"
    runner = _StubDbtRunner(fail=True)

    try:
        _create_source_table(db_connection, source_table)
        pipeline = NightlyPipeline(
            db_connection,
            [
                SourceTableConfig(
                    source_table=source_table,
                    raw_table=raw_table,
                    columns=["id", "name", "updated_at"],
                )
            ],
            raw_schema=raw_schema,
            dbt_runner=runner,
        )

        with pytest.raises(RuntimeError):
            pipeline.run(run_id=run_id, run_date=date.today())

        resp = seeded_client.get("/api/v1/pipeline/runs", params={"limit": 50, "offset": 0})
        assert resp.status_code == 200
        runs = resp.json()["results"]
        matching = next((run for run in runs if run["run_id"] == run_id), None)
        assert matching is not None
        assert matching["status"] == "FAILED"
        assert matching["dbt_status"] == "FAILED"
        assert matching["error"]
    finally:
        _cleanup_pipeline_artifacts(
            db_connection, raw_table, source_table, run_id, raw_schema=raw_schema
        )
