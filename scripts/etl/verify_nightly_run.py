#!/usr/bin/env python3
"""Post-run data-quality verifier for nightly ETL outputs.

Purpose:
- Provide a deterministic pass/fail gate for a specific ``run_date``.
- Surface common quality regressions before downstream consumers rely on data.

Checks performed:
1) Missing run-date data in expected raw tables.
2) Duplicate ``source_pk_hash`` groups within a run-date partition.
3) Freshness SLA breaches based on ``MAX(updated_at)`` lag.
4) Row-count drift against historical successful-run averages.

Outputs and exit behavior:
- Writes structured JSON summary (per-check details + normalized violations).
- Prints human-readable status lines.
- Exits non-zero when any violation exists so CI/schedulers can gate or alert.
"""


from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import date

import psycopg2
from psycopg2 import sql

# Raw tables expected in nightly loads and their logical source PK names (for reporting).
RAW_TABLES = {
    "customers": ("customer_id",),
    "products": ("product_id",),
    "orders": ("order_id",),
    "order_items": ("order_item_id",),
    "inventory_movements": ("movement_id",),
}


@dataclass
class Violation:
    """Normalized violation payload stored in summary JSON and console output."""

    check: str
    detail: str


def _query_value(cur, query, params):
    """Execute a single-row/single-column query and return value or None.

    This helper reduces repeated boilerplate for COUNT/MAX/EXTRACT scalar queries.
    """
    cur.execute(query, params)
    row = cur.fetchone()
    return row[0] if row else None


def parse_args() -> argparse.Namespace:
    """Parse CLI args with sensible defaults for CI and local runs."""
    parser = argparse.ArgumentParser(
        description="Verify nightly ETL run quality gates."
    )
    parser.add_argument("--dsn", default=os.getenv("DATABASE_URL"), required=False)
    parser.add_argument("--run-date", required=True, help="Run date (YYYY-MM-DD)")
    parser.add_argument("--freshness-sla-hours", type=float, default=30.0)
    parser.add_argument("--drift-tolerance-pct", type=float, default=15.0)
    parser.add_argument(
        "--summary-json", default="nightly-artifacts/verify-summary.json"
    )
    return parser.parse_args()


def main() -> int:
    """Run all quality checks and return shell exit status for pipeline gating."""
    args = parse_args()
    if not args.dsn:
        print("ERROR: --dsn or DATABASE_URL is required", file=sys.stderr)
        return 2

    run_date = date.fromisoformat(args.run_date)
    violations: list[Violation] = []
    summary: dict[str, object] = {
        "run_date": run_date.isoformat(),
        "checks": {},
        "violations": [],
    }

    with psycopg2.connect(args.dsn) as conn, conn.cursor() as cur:
        # These lists accumulate table-level failures; each list maps to one check category.
        missing_partitions: list[str] = []
        duplicate_pks: list[dict[str, object]] = []
        freshness_issues: list[dict[str, object]] = []
        drift_issues: list[dict[str, object]] = []

        for table, pk_cols in RAW_TABLES.items():
            qualified_table = sql.Identifier("raw", table)

            # Check 1: ensure table has rows for run_date.
            count_q = sql.SQL("SELECT COUNT(*) FROM {} WHERE run_date = %s").format(
                qualified_table
            )
            row_count = _query_value(cur, count_q, (run_date,))
            summary["checks"].setdefault("row_counts", {})[table] = int(row_count or 0)

            if not row_count:
                missing_partitions.append(table)
                # Skip remaining checks for this table because no partition data exists.
                continue

            # Check 2: duplicate source_pk_hash groups in same run_date partition.
            dup_q = sql.SQL(
                "SELECT COUNT(*) FROM (SELECT source_pk_hash FROM {} WHERE run_date = %s GROUP BY source_pk_hash HAVING COUNT(*) > 1) t"
            ).format(qualified_table)
            dup_count = _query_value(cur, dup_q, (run_date,))
            if dup_count and dup_count > 0:
                duplicate_pks.append(
                    {
                        "table": table,
                        "duplicate_key_groups": int(dup_count),
                        "pk": list(pk_cols),
                    }
                )

            # Check 3: freshness SLA from newest updated_at to now (UTC).
            fresh_q = sql.SQL(
                "SELECT EXTRACT(EPOCH FROM (now() AT TIME ZONE 'utc' - MAX(updated_at)))/3600 FROM {} WHERE run_date = %s"
            ).format(qualified_table)
            lag_hours = _query_value(cur, fresh_q, (run_date,))
            if lag_hours is not None and float(lag_hours) > args.freshness_sla_hours:
                freshness_issues.append(
                    {"table": table, "lag_hours": round(float(lag_hours), 2)}
                )

            # Check 4: drift vs historical baseline from successful previous runs.
            baseline_q = sql.SQL(
                """
                SELECT AVG((row_counts->>%s)::numeric)
                FROM raw.pipeline_runs
                WHERE status = 'SUCCESS' AND run_date < %s AND row_counts ? %s
                """
            )
            cur.execute(baseline_q, (table, run_date, table))
            baseline_avg = cur.fetchone()[0]
            if baseline_avg and float(baseline_avg) > 0:
                drift_pct = (
                    abs(float(row_count) - float(baseline_avg))
                    / float(baseline_avg)
                    * 100.0
                )
                if drift_pct > args.drift_tolerance_pct:
                    drift_issues.append(
                        {
                            "table": table,
                            "row_count": int(row_count),
                            "baseline_avg": round(float(baseline_avg), 2),
                            "drift_pct": round(drift_pct, 2),
                        }
                    )

        # Convert non-empty issue buckets into normalized violation records.
        if missing_partitions:
            violations.append(
                Violation("missing_partitions", ", ".join(missing_partitions))
            )
        if duplicate_pks:
            violations.append(
                Violation("duplicate_primary_keys", json.dumps(duplicate_pks))
            )
        if freshness_issues:
            violations.append(
                Violation("freshness_sla_breach", json.dumps(freshness_issues))
            )
        if drift_issues:
            violations.append(Violation("row_count_drift", json.dumps(drift_issues)))

        # Persist all check details in summary even when no violation exists.
        summary["checks"]["duplicate_primary_keys"] = duplicate_pks
        summary["checks"]["freshness_sla_breach"] = freshness_issues
        summary["checks"]["row_count_drift"] = drift_issues

    # Ensure output directory exists when a parent directory is provided.
    output_dir = os.path.dirname(args.summary_json)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    summary["violations"] = [v.__dict__ for v in violations]
    with open(args.summary_json, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)

    if violations:
        for violation in violations:
            print(f"[FAIL] {violation.check}: {violation.detail}")
        print(f"Verification summary written to {args.summary_json}")
        return 1

    print("Nightly verification passed")
    print(f"Verification summary written to {args.summary_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
