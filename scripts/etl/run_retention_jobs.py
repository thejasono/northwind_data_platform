"""Operational retention job for raw and control-plane pipeline tables.

Purpose:
- Bound storage growth by archiving and purging rows older than retention windows.
- Preserve auditability by snapshotting current pipeline state into history.
- Keep archive/history structures ready (schema + monthly partition).

What this job mutates (non-dry-run):
- Copies old raw rows into ``<table>_archive`` tables, then deletes from raw.
- Deletes old ``pipeline_runs`` and ``pipeline_state_history`` records.
- Inserts the current ``pipeline_state`` snapshot into ``pipeline_state_history``.

Safety and execution model:
- All identifier composition uses ``psycopg2.sql`` for safe dynamic SQL.
- ``--dry-run`` computes eligibility counts and rolls back before exit.
- Returns a JSON summary for operators/automation to inspect affected row counts.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta, timezone

import psycopg2
from psycopg2 import sql

from app.core.config import settings

# Raw landing tables managed by this retention policy.
RAW_TABLES = (
    "customers",
    "products",
    "orders",
    "order_items",
    "inventory_movements",
)


def _month_bounds(day: date) -> tuple[date, date]:
    """Return [start_of_month, start_of_next_month) for partition DDL boundaries."""
    start = day.replace(day=1)
    if day.month == 12:
        end = date(day.year + 1, 1, 1)
    else:
        end = date(day.year, day.month + 1, 1)
    return start, end


def _archive_and_purge_raw_table(
    conn: psycopg2.extensions.connection,
    raw_schema: str,
    archive_schema: str,
    table_name: str,
    cutoff_date: date,
    dry_run: bool,
) -> int:
    """Archive old rows for one raw table and optionally delete them from source.

    Flow for a single table:
    1) Ensure archive table exists (LIKE source table + archived_at column).
    2) Count eligible source rows where run_date < cutoff_date.
    3) If dry-run or no rows: return eligible count without mutating data.
    4) Insert eligible rows into archive table (ON CONFLICT DO NOTHING).
    5) Delete eligible rows from raw table.

    Returns: number of source rows eligible for retention action.
    """
    archive_table = f"{table_name}_archive"
    with conn.cursor() as cur:
        # Mirror source shape to archive table so analytical schema stays compatible.
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {archive_schema}.{archive_table} (
                    LIKE {raw_schema}.{source_table} INCLUDING DEFAULTS INCLUDING CONSTRAINTS,
                    archived_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                """
            ).format(
                archive_schema=sql.Identifier(archive_schema),
                archive_table=sql.Identifier(archive_table),
                raw_schema=sql.Identifier(raw_schema),
                source_table=sql.Identifier(table_name),
            )
        )

        # Compute eligible rows for summary + dry-run behavior.
        cur.execute(
            sql.SQL(
                "SELECT count(*) FROM {raw_schema}.{source_table} WHERE run_date < %s;"
            ).format(
                raw_schema=sql.Identifier(raw_schema),
                source_table=sql.Identifier(table_name),
            ),
            (cutoff_date,),
        )
        row_count = int(cur.fetchone()[0])

        if row_count == 0 or dry_run:
            return row_count

        # Archive first; ON CONFLICT protects reruns when archive has a uniqueness constraint.
        cur.execute(
            sql.SQL(
                """
                INSERT INTO {archive_schema}.{archive_table}
                SELECT *, now()
                FROM {raw_schema}.{source_table}
                WHERE run_date < %s
                ON CONFLICT DO NOTHING;
                """
            ).format(
                archive_schema=sql.Identifier(archive_schema),
                archive_table=sql.Identifier(archive_table),
                raw_schema=sql.Identifier(raw_schema),
                source_table=sql.Identifier(table_name),
            ),
            (cutoff_date,),
        )

        # Purge after archival copy is attempted.
        cur.execute(
            sql.SQL(
                "DELETE FROM {raw_schema}.{source_table} WHERE run_date < %s;"
            ).format(
                raw_schema=sql.Identifier(raw_schema),
                source_table=sql.Identifier(table_name),
            ),
            (cutoff_date,),
        )
    return row_count


def run_retention_job(
    raw_schema: str,
    archive_schema: str,
    raw_retention_days: int,
    control_retention_days: int,
    dry_run: bool,
) -> dict[str, object]:
    """Execute full retention pass and return a JSON-serializable summary.

    Retention windows:
    - raw tables: run_date older than today - raw_retention_days
    - control tables (pipeline_runs/pipeline_state_history): older than today - control_retention_days
    """
    today = datetime.now(timezone.utc).date()
    cutoff_raw = today - timedelta(days=raw_retention_days)
    cutoff_control = today - timedelta(days=control_retention_days)
    summary: dict[str, object] = {
        "cutoff_raw": cutoff_raw.isoformat(),
        "cutoff_control": cutoff_control.isoformat(),
        "raw_tables": {},
    }

    conn = psycopg2.connect(settings.database_url)
    try:
        with conn.cursor() as cur:
            # Ensure archive schema exists once per run.
            cur.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {};").format(
                    sql.Identifier(archive_schema)
                )
            )

            # Ensure monthly partition for today's pipeline_state snapshot exists.
            state_part_start, state_part_end = _month_bounds(today)
            partition_name = f"pipeline_state_history_{today.strftime('%Y_%m')}"
            cur.execute(
                sql.SQL(
                    """
                    CREATE TABLE IF NOT EXISTS {raw_schema}.{partition_name}
                    PARTITION OF {raw_schema}.pipeline_state_history
                    FOR VALUES FROM (%s) TO (%s);
                    """
                ).format(
                    raw_schema=sql.Identifier(raw_schema),
                    partition_name=sql.Identifier(partition_name),
                ),
                (state_part_start, state_part_end),
            )

            # Snapshot current mutable pipeline_state into append-only-ish history partition.
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {raw_schema}.pipeline_state_history
                    (snapshot_date, source_table, last_watermark, run_id, last_pk, captured_at)
                    SELECT %s, source_table, watermark, last_run_id, COALESCE(last_pk::jsonb, '[]'::jsonb), now()
                    FROM {raw_schema}.pipeline_state
                    ON CONFLICT (snapshot_date, source_table) DO UPDATE
                    SET last_watermark = EXCLUDED.last_watermark,
                        run_id = EXCLUDED.run_id,
                        last_pk = EXCLUDED.last_pk,
                        captured_at = EXCLUDED.captured_at;
                    """
                ).format(raw_schema=sql.Identifier(raw_schema)),
                (today,),
            )

        # Process each raw table independently and capture eligible row counts in summary.
        for table_name in RAW_TABLES:
            archived_rows = _archive_and_purge_raw_table(
                conn,
                raw_schema=raw_schema,
                archive_schema=archive_schema,
                table_name=table_name,
                cutoff_date=cutoff_raw,
                dry_run=dry_run,
            )
            summary["raw_tables"][table_name] = {"rows_eligible": archived_rows}

        with conn.cursor() as cur:
            # Copy old pipeline_runs records into archive table before deletion.
            cur.execute(
                sql.SQL(
                    """
                    INSERT INTO {archive_schema}.pipeline_runs_archive
                    (run_id, run_date, status, run_ts, started_at, finished_at, rows_loaded, row_counts, dbt_status, error, run_duration_ms, trace_id, span_id, archived_at)
                    SELECT run_id, run_date, status, run_ts, started_at, finished_at, rows_loaded, row_counts, dbt_status, error, run_duration_ms, trace_id, span_id, now()
                    FROM {raw_schema}.pipeline_runs
                    WHERE run_date < %s
                    ON CONFLICT (run_id) DO NOTHING;
                    """
                ).format(
                    archive_schema=sql.Identifier(archive_schema),
                    raw_schema=sql.Identifier(raw_schema),
                ),
                (cutoff_control,),
            )

            # Count eligible control rows (used for both dry-run and reporting).
            cur.execute(
                sql.SQL(
                    "SELECT count(*) FROM {raw_schema}.pipeline_runs WHERE run_date < %s;"
                ).format(raw_schema=sql.Identifier(raw_schema)),
                (cutoff_control,),
            )
            control_eligible = int(cur.fetchone()[0])

            # FK policy is ON DELETE SET NULL for raw.pipeline_state.last_run_id, so
            # no pre-delete reference cleanup is required for pipeline_runs retention.
            cur.execute(
                sql.SQL(
                    """
                    SELECT count(*)
                    FROM {raw_schema}.pipeline_state ps
                    JOIN {raw_schema}.pipeline_runs pr
                      ON pr.run_id = ps.last_run_id
                    WHERE pr.run_date < %s;
                    """
                ).format(raw_schema=sql.Identifier(raw_schema)),
                (cutoff_control,),
            )
            referenced_control_eligible = int(cur.fetchone()[0])

            cur.execute(
                sql.SQL(
                    "SELECT count(*) FROM {raw_schema}.pipeline_state_history WHERE snapshot_date < %s;"
                ).format(raw_schema=sql.Identifier(raw_schema)),
                (cutoff_control,),
            )
            history_eligible = int(cur.fetchone()[0])

            # Purge control tables only when not in dry-run mode.
            if not dry_run:
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {raw_schema}.pipeline_runs WHERE run_date < %s;"
                    ).format(raw_schema=sql.Identifier(raw_schema)),
                    (cutoff_control,),
                )
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {raw_schema}.pipeline_state_history WHERE snapshot_date < %s;"
                    ).format(raw_schema=sql.Identifier(raw_schema)),
                    (cutoff_control,),
                )

        summary["pipeline_runs"] = {
            "rows_eligible": control_eligible,
            "rows_referenced_by_pipeline_state": referenced_control_eligible,
            "fk_delete_policy": "SET NULL",
        }
        summary["pipeline_state_history"] = {"rows_eligible": history_eligible}

        # Dry-run intentionally performs all reads/counts and then rolls transaction back.
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
        return summary
    finally:
        conn.close()


def main() -> int:
    """CLI entrypoint for operators/automation."""
    parser = argparse.ArgumentParser(
        description="Archive and purge raw/control records by retention windows"
    )
    parser.add_argument("--raw-schema", default=settings.raw_schema)
    parser.add_argument("--archive-schema", default="archive")
    parser.add_argument("--raw-retention-days", type=int, default=90)
    parser.add_argument("--control-retention-days", type=int, default=365)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    summary = run_retention_job(
        raw_schema=args.raw_schema,
        archive_schema=args.archive_schema,
        raw_retention_days=args.raw_retention_days,
        control_retention_days=args.control_retention_days,
        dry_run=args.dry_run,
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
