from __future__ import annotations

import json

from scripts.dr.verify_restore_drill import verify_drills


def _manual_payload() -> dict:
    return {
        "drill_date": "2026-02-18",
        "signed_timestamps": {
            "drill_started_at": "2026-02-18T10:00:00Z",
            "restore_completed_at": "2026-02-18T10:30:00Z",
            "verification_completed_at": "2026-02-18T10:35:00Z",
            "signed_at": "2026-02-18T10:40:00Z",
        },
        "restore_regions": [
            {
                "region": "us-east-1",
                "restore_started_at": "2026-02-18T10:00:00Z",
                "restore_completed_at": "2026-02-18T10:30:00Z",
                "recovery_checkpoint_id": "wal-2026-02-18T10:20:00Z",
            }
        ],
        "manifest": {},
    }


def _restore_script_payload() -> dict:
    return {
        "artifact_type": "restore_validation",
        "snapshot_id": "snapshot-20260218T100000Z",
        "started_at": "2026-02-18T10:00:00Z",
        "completed_at": "2026-02-18T10:30:00Z",
        "recovery_checkpoint_id": "logical-2026-02-18T10:20:00Z",
        "integrity_checks": {
            "orders": {"row_count": 10, "duplicate_key_count": 0},
            "order_items": {"row_count": 20, "duplicate_key_count": 0},
            "inventory_movements": {"row_count": 30, "duplicate_key_count": 0},
            "idempotency_keys": {"row_count": 40, "duplicate_key_count": 0},
        },
        "integrity_passed": True,
    }


def test_verify_restore_drill_passes(tmp_path):
    drills = tmp_path / "drills"
    drills.mkdir()
    (drills / "backup-restore-ok.json").write_text(json.dumps(_manual_payload()))
    targets = tmp_path / "targets.md"
    targets.write_text("RPO: 15 minutes\nRTO: 60 minutes\n")

    report = verify_drills(drills, targets)
    assert report["status"] == "pass"


def test_verify_restore_drill_fails_invalid_timestamp_order(tmp_path):
    drills = tmp_path / "drills"
    drills.mkdir()
    payload = _manual_payload()
    payload["signed_timestamps"]["restore_completed_at"] = "2026-02-18T09:30:00Z"
    (drills / "backup-restore-bad.json").write_text(json.dumps(payload))
    targets = tmp_path / "targets.md"
    targets.write_text("RPO: 15 minutes\nRTO: 60 minutes\n")

    report = verify_drills(drills, targets)
    assert report["status"] == "fail"


def test_verify_restore_drill_fails_rto_breach(tmp_path):
    drills = tmp_path / "drills"
    drills.mkdir()
    payload = _manual_payload()
    payload["restore_regions"][0]["restore_completed_at"] = "2026-02-18T11:45:00Z"
    (drills / "backup-restore-late.json").write_text(json.dumps(payload))
    targets = tmp_path / "targets.md"
    targets.write_text("RPO: 15 minutes\nRTO: 30 minutes\n")

    report = verify_drills(drills, targets)
    assert report["status"] == "fail"


def test_verify_restore_drill_fails_missing_region_data(tmp_path):
    drills = tmp_path / "drills"
    drills.mkdir()
    payload = _manual_payload()
    payload["restore_regions"][0].pop("region")
    (drills / "backup-restore-missing.json").write_text(json.dumps(payload))
    targets = tmp_path / "targets.md"
    targets.write_text("RPO: 15 minutes\nRTO: 60 minutes\n")

    report = verify_drills(drills, targets)
    assert report["status"] == "fail"


def test_verify_restore_drill_accepts_script_restore_artifact(tmp_path):
    drills = tmp_path / "drills"
    drills.mkdir()
    (drills / "snapshot-restore-report.json").write_text(
        json.dumps(_restore_script_payload())
    )
    targets = tmp_path / "targets.md"
    targets.write_text("RPO: 15 minutes\nRTO: 60 minutes\n")

    report = verify_drills(drills, targets)
    assert report["status"] == "pass"


def test_verify_restore_drill_fails_script_restore_missing_table(tmp_path):
    drills = tmp_path / "drills"
    drills.mkdir()
    payload = _restore_script_payload()
    payload["integrity_checks"].pop("orders")
    (drills / "snapshot-restore-report.json").write_text(json.dumps(payload))
    targets = tmp_path / "targets.md"
    targets.write_text("RPO: 15 minutes\nRTO: 60 minutes\n")

    report = verify_drills(drills, targets)
    assert report["status"] == "fail"
