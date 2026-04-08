#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import subprocess
from datetime import date

import psycopg2
from psycopg2 import sql

from scripts.pipeline.run_nightly import LocalDbtRunner


def _publish_analytics_views(
    *,
    dsn: str,
    source_schema: str = "analytics_analytics",
    exposed_schema: str = "analytics",
) -> None:
    if source_schema == exposed_schema:
        return

    with psycopg2.connect(dsn) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(
                    sql.Identifier(exposed_schema)
                )
            )
            cursor.execute(
                """
                SELECT table_name
                FROM information_schema.views
                WHERE table_schema = %s
                ORDER BY table_name
                """,
                (source_schema,),
            )
            for (view_name,) in cursor.fetchall():
                cursor.execute(
                    sql.SQL(
                        "CREATE OR REPLACE VIEW {}.{} AS SELECT * FROM {}.{}"
                    ).format(
                        sql.Identifier(exposed_schema),
                        sql.Identifier(view_name),
                        sql.Identifier(source_schema),
                        sql.Identifier(view_name),
                    )
                )
        conn.commit()


def _update_pipeline_run(
    *,
    dsn: str,
    raw_schema: str,
    run_id: str,
    dbt_status: str,
    run_date: date,
    error: str | None = None,
) -> None:
    query = sql.SQL(
        """
        UPDATE {tbl}
        SET dbt_status = %s,
            finished_at = now(),
            error = CASE
              WHEN %s IS NULL OR %s = '' THEN error
              ELSE %s
            END
        WHERE run_id = %s
          AND run_date = %s;
        """
    ).format(tbl=sql.Identifier(raw_schema, "pipeline_runs"))

    with psycopg2.connect(dsn) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                query,
                (dbt_status, error, error, error, run_id, run_date),
            )
            if cursor.rowcount != 1:
                raise SystemExit(
                    f"Expected exactly one pipeline_runs row for run_id={run_id!r} run_date={run_date.isoformat()!r}"
                )
        conn.commit()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the production dbt stage and persist dbt completion into raw.pipeline_runs."
    )
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-date", required=True)
    parser.add_argument("--raw-schema", default=os.getenv("RAW_SCHEMA", "raw"))
    parser.add_argument("--project-dir", default=".")
    parser.add_argument("--profiles-dir", default=".")
    parser.add_argument("--target")
    parser.add_argument(
        "--dbt-run-selection-mode",
        default=os.getenv("DBT_RUN_SELECTION_MODE", "single"),
        help="dbt run selection mode: single (default) or range.",
    )
    parser.add_argument(
        "--dbt-range-start-date",
        default=os.getenv("DBT_RANGE_START_DATE"),
        help="Inclusive start date (YYYY-MM-DD) for dbt range mode.",
    )
    parser.add_argument(
        "--dbt-range-end-date",
        default=os.getenv("DBT_RANGE_END_DATE"),
        help="Inclusive end date (YYYY-MM-DD) for dbt range mode.",
    )
    args = parser.parse_args()

    run_date = date.fromisoformat(args.run_date)
    runner = LocalDbtRunner(
        project_dir=args.project_dir,
        profiles_dir=args.profiles_dir,
        target=args.target,
        raw_schema=args.raw_schema,
        dbt_run_selection_mode=args.dbt_run_selection_mode,
        dbt_range_start_date=args.dbt_range_start_date,
        dbt_range_end_date=args.dbt_range_end_date,
    )

    try:
        runner.run(run_id=args.run_id, run_date=run_date)
        _publish_analytics_views(
            dsn=args.dsn,
            source_schema=os.getenv("DBT_PUBLISHED_SCHEMA", "analytics_analytics"),
            exposed_schema=os.getenv("ANALYTICS_SCHEMA", "analytics"),
        )
    except subprocess.CalledProcessError as exc:
        _update_pipeline_run(
            dsn=args.dsn,
            raw_schema=args.raw_schema,
            run_id=args.run_id,
            run_date=run_date,
            dbt_status="FAILED",
            error=str(exc),
        )
        raise
    except Exception as exc:  # noqa: BLE001
        _update_pipeline_run(
            dsn=args.dsn,
            raw_schema=args.raw_schema,
            run_id=args.run_id,
            run_date=run_date,
            dbt_status="FAILED",
            error=str(exc),
        )
        raise

    _update_pipeline_run(
        dsn=args.dsn,
        raw_schema=args.raw_schema,
        run_id=args.run_id,
        run_date=run_date,
        dbt_status="SUCCESS",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
