#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path

CRITICAL_TABLES = {
    "orders": ("app.orders", "order_id"),
    "order_items": ("app.order_items", "order_item_id"),
    "inventory_movements": ("app.inventory_movements", "movement_id"),
    "idempotency_keys": ("app.idempotency_keys", "idempotency_key"),
}


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def _sql_scalar(dsn: str, sql: str) -> str:
    result = subprocess.check_output(["psql", dsn, "-t", "-A", "-v", "ON_ERROR_STOP=1", "-c", sql], text=True)
    return result.strip()


def _table_checks(dsn: str) -> dict[str, dict[str, int | str]]:
    report: dict[str, dict[str, int | str]] = {}
    for logical_name, (table_name, key_col) in CRITICAL_TABLES.items():
        row_count = int(_sql_scalar(dsn, f"SELECT COUNT(*) FROM {table_name};"))
        duplicate_keys = int(
            _sql_scalar(
                dsn,
                f"SELECT COUNT(*) FROM (SELECT {key_col} FROM {table_name} GROUP BY {key_col} HAVING COUNT(*) > 1) d;",
            )
        )
        checksum = _sql_scalar(
            dsn,
            " ".join(
                [
                    "SELECT COALESCE(md5(string_agg(row_hash, '' ORDER BY row_hash)), md5(''))",
                    "FROM (",
                    f"  SELECT md5(row_to_json(t)::text) AS row_hash FROM {table_name} AS t",
                    ") checks;",
                ]
            ),
        )
        report[logical_name] = {
            "table": table_name,
            "row_count": row_count,
            "duplicate_key_count": duplicate_keys,
            "content_checksum": checksum,
        }
    return report


def restore(backup_report: Path, target_admin_dsn: str, output_dir: Path, target_db: str | None) -> Path:
    started_at = _iso_now()
    payload = json.loads(backup_report.read_text(encoding="utf-8"))
    snapshot_id = str(payload["snapshot_id"])
    artifacts = payload.get("checksums", [])
    if not artifacts:
        raise ValueError("backup report has no checksums entries")
    dump_path = Path(str(artifacts[0]["artifact_path"]))

    restore_db = target_db or f"dr_restore_{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S')}"
    _run(["psql", target_admin_dsn, "-v", "ON_ERROR_STOP=1", "-c", f"DROP DATABASE IF EXISTS {restore_db};"])
    _run(["psql", target_admin_dsn, "-v", "ON_ERROR_STOP=1", "-c", f"CREATE DATABASE {restore_db} TEMPLATE template0;"])

    if target_admin_dsn.rsplit("/", 1)[-1] == "postgres":
        target_restore_dsn = f"{target_admin_dsn.rsplit('/', 1)[0]}/{restore_db}"
    else:
        target_restore_dsn = target_admin_dsn

    _run(["pg_restore", "--no-owner", "--no-privileges", "--clean", "--if-exists", "--dbname", target_restore_dsn, str(dump_path)])
    integrity = _table_checks(target_restore_dsn)
    completed_at = _iso_now()

    integrity_passed = all(int(stats["duplicate_key_count"]) == 0 for stats in integrity.values())
    report = {
        "artifact_type": "restore_validation",
        "snapshot_id": snapshot_id,
        "backup_report": str(backup_report),
        "restore_target": {
            "database": restore_db,
            "dsn": target_restore_dsn,
        },
        "started_at": started_at,
        "completed_at": completed_at,
        "integrity_checks": integrity,
        "integrity_passed": integrity_passed,
        "recovery_checkpoint_id": payload.get("recovery_checkpoint_id"),
        "combined_checksum": payload.get("combined_checksum"),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / f"{snapshot_id}.restore_report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Restore DR backup into isolated database and verify critical table integrity.")
    parser.add_argument("--backup-report", required=True)
    parser.add_argument("--target-admin-dsn", default=os.getenv("DR_TARGET_ADMIN_DSN"), required=os.getenv("DR_TARGET_ADMIN_DSN") is None)
    parser.add_argument("--output-dir", default="artifacts/dr")
    parser.add_argument("--target-db")
    args = parser.parse_args()

    report_path = restore(Path(args.backup_report), args.target_admin_dsn, Path(args.output_dir), args.target_db)
    print(report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
