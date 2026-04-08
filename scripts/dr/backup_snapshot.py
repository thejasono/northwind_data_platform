#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _redact_dsn(dsn: str) -> str:
    if "@" not in dsn:
        return dsn
    prefix, suffix = dsn.rsplit("@", 1)
    if ":" not in prefix:
        return dsn
    user = prefix.split(":", 1)[0]
    return f"{user}:***@{suffix}"


def run_backup(source_dsn: str, output_dir: Path, snapshot_id: str) -> Path:
    started_at = _iso_now()
    backup_root = output_dir / snapshot_id
    backup_root.mkdir(parents=True, exist_ok=False)

    dump_path = backup_root / f"{snapshot_id}.dump"
    _run(
        [
            "pg_dump",
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            "--file",
            str(dump_path),
            source_dsn,
        ]
    )

    checksums: list[dict[str, str | int]] = []
    digest = _sha256(dump_path)
    checksums.append(
        {
            "artifact_path": str(dump_path),
            "sha256": digest,
            "size_bytes": dump_path.stat().st_size,
        }
    )

    combined = hashlib.sha256("\n".join(str(item["sha256"]) for item in checksums).encode("utf-8")).hexdigest()
    completed_at = _iso_now()

    report = {
        "artifact_type": "backup_snapshot",
        "snapshot_id": snapshot_id,
        "source": {"dsn": _redact_dsn(source_dsn)},
        "started_at": started_at,
        "completed_at": completed_at,
        "recovery_checkpoint_id": f"logical-{completed_at}",
        "checksums": checksums,
        "combined_checksum": combined,
        "tooling": {"pg_dump_version": subprocess.check_output(["pg_dump", "--version"], text=True).strip()},
    }

    report_path = output_dir / f"{snapshot_id}.backup_report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Create reproducible Postgres logical backup with checksums.")
    parser.add_argument("--source-dsn", default=os.getenv("DR_SOURCE_DSN"), required=os.getenv("DR_SOURCE_DSN") is None)
    parser.add_argument("--output-dir", default="artifacts/dr")
    parser.add_argument("--snapshot-id", help="Optional immutable snapshot id; defaults to UTC timestamp.")
    args = parser.parse_args()

    snapshot_id = args.snapshot_id or dt.datetime.now(dt.timezone.utc).strftime("snapshot-%Y%m%dT%H%M%SZ")
    report_path = run_backup(args.source_dsn, Path(args.output_dir), snapshot_id)
    print(report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
