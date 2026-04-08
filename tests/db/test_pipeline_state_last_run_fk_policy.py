from __future__ import annotations

from datetime import date, datetime, timedelta, timezone


def test_pipeline_runs_delete_sets_pipeline_state_last_run_id_null(db_connection):
    run_id = "fk-policy-delete-case-a"
    source_table = "fk_policy_case_a"
    old_run_date = date.today() - timedelta(days=800)

    with db_connection.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.pipeline_runs
                (run_id, run_date, status, run_ts, started_at)
            VALUES
                (%s, %s, 'success', now(), now())
            ON CONFLICT (run_id) DO UPDATE
            SET run_date = EXCLUDED.run_date,
                status = EXCLUDED.status,
                run_ts = EXCLUDED.run_ts,
                started_at = EXCLUDED.started_at;
            """,
            (run_id, old_run_date),
        )
        cur.execute(
            """
            INSERT INTO raw.pipeline_state
                (source_table, watermark, last_pk, last_run_id, updated_at)
            VALUES
                (%s, %s, NULL, %s, now())
            ON CONFLICT (source_table) DO UPDATE
            SET watermark = EXCLUDED.watermark,
                last_run_id = EXCLUDED.last_run_id,
                updated_at = now();
            """,
            (source_table, datetime.now(timezone.utc), run_id),
        )

        cur.execute("DELETE FROM raw.pipeline_runs WHERE run_id = %s;", (run_id,))
        cur.execute(
            "SELECT last_run_id FROM raw.pipeline_state WHERE source_table = %s;",
            (source_table,),
        )
        assert cur.fetchone()[0] is None


def test_retention_deletes_old_referenced_runs_without_precleanup(db_connection):
    run_id = "fk-policy-retention-case-a"
    source_table = "fk_policy_case_retention"
    old_run_date = date.today() - timedelta(days=800)

    with db_connection.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.pipeline_runs
                (run_id, run_date, status, run_ts, started_at)
            VALUES
                (%s, %s, 'success', now(), now())
            ON CONFLICT (run_id) DO UPDATE
            SET run_date = EXCLUDED.run_date,
                status = EXCLUDED.status,
                run_ts = EXCLUDED.run_ts,
                started_at = EXCLUDED.started_at;
            """,
            (run_id, old_run_date),
        )
        cur.execute(
            """
            INSERT INTO raw.pipeline_state
                (source_table, watermark, last_pk, last_run_id, updated_at)
            VALUES
                (%s, %s, NULL, %s, now())
            ON CONFLICT (source_table) DO UPDATE
            SET watermark = EXCLUDED.watermark,
                last_run_id = EXCLUDED.last_run_id,
                updated_at = now();
            """,
            (source_table, datetime.now(timezone.utc), run_id),
        )

    from scripts.etl import run_retention_jobs

    run_retention_jobs.settings.database_url = db_connection.dsn

    summary = run_retention_jobs.run_retention_job(
        raw_schema="raw",
        archive_schema="archive",
        raw_retention_days=90,
        control_retention_days=365,
        dry_run=False,
    )

    with db_connection.cursor() as cur:
        cur.execute("SELECT 1 FROM raw.pipeline_runs WHERE run_id = %s;", (run_id,))
        assert cur.fetchone() is None

        cur.execute(
            "SELECT last_run_id FROM raw.pipeline_state WHERE source_table = %s;",
            (source_table,),
        )
        assert cur.fetchone()[0] is None

    assert summary["pipeline_runs"]["fk_delete_policy"] == "SET NULL"
    assert summary["pipeline_runs"]["rows_referenced_by_pipeline_state"] >= 1
