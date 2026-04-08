#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

TIMESTAMP_RE = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)")


def _parse_ts(raw: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp missing timezone")
    return parsed.astimezone(dt.timezone.utc)


def _parse_targets(path: Path) -> tuple[float, float]:
    text = path.read_text(encoding="utf-8")
    rpo_match = re.search(r"RPO:\s*(\d+)\s*minutes", text)
    rto_match = re.search(r"RTO:\s*(\d+)\s*minutes", text)
    if not rpo_match or not rto_match:
        raise ValueError(f"unable to parse RPO/RTO targets from {path}")
    return float(rpo_match.group(1)), float(rto_match.group(1))


def _checkpoint_time(region: dict) -> dt.datetime | None:
    checkpoint_id = str(region.get("recovery_checkpoint_id", ""))
    match = TIMESTAMP_RE.search(checkpoint_id)
    if not match:
        return None
    return _parse_ts(match.group(1))


def _verify_manual_drill(
    path: Path, payload: dict, target_rpo: float, target_rto: float
) -> dict:
    failures: list[str] = []
    required_top = ("drill_date", "signed_timestamps", "restore_regions", "manifest")
    for field in required_top:
        if field not in payload:
            failures.append(f"missing required field: {field}")

    signed = payload.get("signed_timestamps", {})
    for field in (
        "drill_started_at",
        "restore_completed_at",
        "verification_completed_at",
        "signed_at",
    ):
        if field not in signed:
            failures.append(f"missing signed_timestamps.{field}")

    regions = payload.get("restore_regions")
    if not isinstance(regions, list) or not regions:
        failures.append("restore_regions must be a non-empty list")
        regions = []

    started_times: list[dt.datetime] = []
    completed_times: list[dt.datetime] = []
    checkpoint_times: list[dt.datetime] = []

    if not failures:
        try:
            drill_started = _parse_ts(str(signed["drill_started_at"]))
            restore_completed = _parse_ts(str(signed["restore_completed_at"]))
            verification_completed = _parse_ts(str(signed["verification_completed_at"]))
            signed_at = _parse_ts(str(signed["signed_at"]))
            ordered = [
                drill_started,
                restore_completed,
                verification_completed,
                signed_at,
            ]
            if ordered != sorted(ordered):
                failures.append("signed_timestamps order invalid")
        except ValueError as exc:
            failures.append(f"invalid signed_timestamps: {exc}")
            drill_started = restore_completed = verification_completed = signed_at = None  # type: ignore[assignment]

        for idx, region in enumerate(regions):
            if not isinstance(region, dict):
                failures.append(f"restore_regions[{idx}] must be an object")
                continue
            for key in (
                "region",
                "restore_started_at",
                "restore_completed_at",
                "recovery_checkpoint_id",
            ):
                if key not in region or not region.get(key):
                    failures.append(f"restore_regions[{idx}].{key} is required")
            if not all(
                region.get(key)
                for key in ("restore_started_at", "restore_completed_at", "region")
            ):
                continue
            try:
                region_start = _parse_ts(str(region["restore_started_at"]))
                region_end = _parse_ts(str(region["restore_completed_at"]))
            except ValueError as exc:
                failures.append(f"restore_regions[{idx}] invalid timestamp ({exc})")
                continue
            if region_start > region_end:
                failures.append(f"restore_regions[{idx}] completed before started")
            started_times.append(region_start)
            completed_times.append(region_end)
            checkpoint = _checkpoint_time(region)
            if checkpoint is None:
                failures.append(
                    f"restore_regions[{idx}] recovery_checkpoint_id must contain ISO timestamp"
                )
            else:
                checkpoint_times.append(checkpoint)

        if started_times and completed_times:
            if min(started_times) > max(completed_times):
                failures.append("region restore timestamps are inconsistent")
        if drill_started and started_times and drill_started > min(started_times):
            failures.append(
                "drill_started_at must be <= earliest region restore_started_at"
            )

    restore_duration = None
    checkpoint_age = None
    if not failures and started_times and completed_times and checkpoint_times:
        restore_duration = (
            max(completed_times) - min(started_times)
        ).total_seconds() / 60
        checkpoint_age = (
            max(completed_times) - max(checkpoint_times)
        ).total_seconds() / 60
        if restore_duration > target_rto:
            failures.append(
                f"restore duration breach: {restore_duration:.1f}m > RTO target {target_rto:.1f}m"
            )
        if checkpoint_age > target_rpo:
            failures.append(
                f"checkpoint age breach: {checkpoint_age:.1f}m > RPO target {target_rpo:.1f}m"
            )

    return {
        "file": str(path),
        "passed": not failures,
        "restore_duration_minutes": restore_duration,
        "checkpoint_age_minutes": checkpoint_age,
        "target_rto_minutes": target_rto,
        "target_rpo_minutes": target_rpo,
        "failures": failures,
    }


def _verify_script_artifacts(
    path: Path, payload: dict, target_rpo: float, target_rto: float
) -> dict:
    failures: list[str] = []
    for field in ("snapshot_id", "started_at", "completed_at", "recovery_checkpoint_id"):
        if not payload.get(field):
            failures.append(f"missing required field: {field}")

    restore_duration = None
    checkpoint_age = None
    if not failures:
        try:
            started_at = _parse_ts(str(payload["started_at"]))
            completed_at = _parse_ts(str(payload["completed_at"]))
            checkpoint_at = _checkpoint_time(payload)
            if checkpoint_at is None:
                raise ValueError(
                    "recovery_checkpoint_id must contain ISO timestamp"
                )
            if started_at > completed_at:
                failures.append("completed_at precedes started_at")
            restore_duration = (completed_at - started_at).total_seconds() / 60
            checkpoint_age = (completed_at - checkpoint_at).total_seconds() / 60
            if restore_duration > target_rto:
                failures.append(
                    f"restore duration breach: {restore_duration:.1f}m > RTO target {target_rto:.1f}m"
                )
            if checkpoint_age > target_rpo:
                failures.append(
                    f"checkpoint age breach: {checkpoint_age:.1f}m > RPO target {target_rpo:.1f}m"
                )
        except ValueError as exc:
            failures.append(f"invalid script artifact timestamps: {exc}")

    if payload.get("artifact_type") == "restore_validation":
        checks = payload.get("integrity_checks")
        if not isinstance(checks, dict):
            failures.append("integrity_checks must be an object")
        else:
            for table in (
                "orders",
                "order_items",
                "inventory_movements",
                "idempotency_keys",
            ):
                if table not in checks:
                    failures.append(f"integrity_checks.{table} is required")
            if payload.get("integrity_passed") is not True:
                failures.append("integrity_passed must be true")

    if payload.get("artifact_type") == "backup_snapshot" and not payload.get("checksums"):
        failures.append("checksums must be a non-empty list")

    return {
        "file": str(path),
        "passed": not failures,
        "restore_duration_minutes": restore_duration,
        "checkpoint_age_minutes": checkpoint_age,
        "target_rto_minutes": target_rto,
        "target_rpo_minutes": target_rpo,
        "failures": failures,
    }


def _verify_file(path: Path, payload: dict, target_rpo: float, target_rto: float) -> dict:
    artifact_type = payload.get("artifact_type")
    if artifact_type in {"backup_snapshot", "restore_validation"}:
        return _verify_script_artifacts(path, payload, target_rpo, target_rto)
    return _verify_manual_drill(path, payload, target_rpo, target_rto)


def verify_drills(artifact_dir: Path, targets_doc: Path) -> dict:
    target_rpo, target_rto = _parse_targets(targets_doc)
    files = sorted(artifact_dir.glob("*.json"))
    if not files:
        return {
            "status": "fail",
            "failures": [f"no restore drill artifacts found in {artifact_dir}"],
            "results": [],
        }

    results = []
    failures: list[str] = []
    for file_path in files:
        try:
            payload = json.loads(file_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            failures.append(f"{file_path}: invalid json ({exc})")
            continue
        result = _verify_file(
            file_path, payload, target_rpo=target_rpo, target_rto=target_rto
        )
        results.append(result)
        failures.extend(f"{file_path}: {failure}" for failure in result["failures"])

    return {
        "status": "pass" if not failures else "fail",
        "failures": failures,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifact-dir", default="docs/archive/2026/release-02/review/evidence/drills")
    parser.add_argument(
        "--targets-doc", default="docs/domains/operations/rpo-rto-and-restore.md"
    )
    parser.add_argument("--output", default="artifacts/dr_restore_verification.json")
    args = parser.parse_args()

    report = verify_drills(Path(args.artifact_dir), Path(args.targets_doc))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"wrote DR restore verification report: {output}")

    if report["status"] != "pass":
        print("DR restore drill verification failed:", file=sys.stderr)
        for failure in report["failures"]:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("DR restore drill verification passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
