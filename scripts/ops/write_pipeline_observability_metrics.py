#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor


def to_epoch(value: dt.datetime | None) -> int:
    if value is None:
        return 0
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return int(value.timestamp())


def main() -> int:
    parser = argparse.ArgumentParser(description="Write pipeline success observability metrics for node_exporter textfile collector.")
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-date", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--raw-schema", default="raw")
    args = parser.parse_args()

    query = f"""
        SELECT run_id, run_date, status, dbt_status, started_at, finished_at
        FROM {args.raw_schema}.pipeline_runs
        WHERE run_id = %s
        LIMIT 1
    """
    with psycopg2.connect(args.dsn) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(query, (args.run_id,))
            row = cursor.fetchone()

    if row is None:
        raise SystemExit(f"pipeline run {args.run_id!r} not found in {args.raw_schema}.pipeline_runs")

    status = 1 if row["status"] == "SUCCESS" else 0
    dbt_status = 1 if row.get("dbt_status") == "SUCCESS" else 0
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        "\n".join(
            [
                "# HELP northwind_pipeline_ingest_last_success Unix timestamp of the most recent successful ingestion stage for the orchestrated run.",
                "# TYPE northwind_pipeline_ingest_last_success gauge",
                f'northwind_pipeline_ingest_last_success{{run_id="{args.run_id}",run_date="{args.run_date}"}} {to_epoch(row.get("finished_at") or row.get("started_at")) if status else 0}',
                "# HELP northwind_pipeline_dbt_last_success Unix timestamp of the most recent successful dbt stage for the orchestrated run.",
                "# TYPE northwind_pipeline_dbt_last_success gauge",
                f'northwind_pipeline_dbt_last_success{{run_id="{args.run_id}",run_date="{args.run_date}"}} {to_epoch(row.get("finished_at") or row.get("started_at")) if dbt_status else 0}',
                "# HELP northwind_pipeline_run_status Durable status markers for the orchestrated run.",
                "# TYPE northwind_pipeline_run_status gauge",
                f'northwind_pipeline_run_status{{run_id="{args.run_id}",run_date="{args.run_date}",stage="ingest"}} {status}',
                f'northwind_pipeline_run_status{{run_id="{args.run_id}",run_date="{args.run_date}",stage="dbt"}} {dbt_status}',
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
