#!/usr/bin/env bash
set -euo pipefail

SOURCE_DSN="${DR_SOURCE_DSN:?DR_SOURCE_DSN is required}"
TARGET_ADMIN_DSN="${DR_TARGET_ADMIN_DSN:?DR_TARGET_ADMIN_DSN is required}"
OUTPUT_DIR="${DR_OUTPUT_DIR:-artifacts/dr}"
TARGETS_DOC="${DR_TARGETS_DOC:-docs/domains/operations/rpo-rto-and-restore.md}"
EVIDENCE_OUT="${DR_EVIDENCE_OUT:-artifacts/dr/drill_evidence.json}"
SNAPSHOT_ID="${DR_SNAPSHOT_ID:-drill-$(date -u +%Y%m%dT%H%M%SZ)}"

python scripts/dr/backup_snapshot.py \
  --source-dsn "$SOURCE_DSN" \
  --output-dir "$OUTPUT_DIR" \
  --snapshot-id "$SNAPSHOT_ID"

python scripts/dr/restore_snapshot.py \
  --backup-report "$OUTPUT_DIR/$SNAPSHOT_ID.backup_report.json" \
  --target-admin-dsn "$TARGET_ADMIN_DSN" \
  --output-dir "$OUTPUT_DIR"

python scripts/dr/verify_restore_drill.py \
  --artifact-dir "$OUTPUT_DIR" \
  --targets-doc "$TARGETS_DOC" \
  --output "$OUTPUT_DIR/dr_restore_verification.json"

python - <<'PY'
from __future__ import annotations
import json
from pathlib import Path
import os

output_dir = Path(os.environ.get('DR_OUTPUT_DIR', 'artifacts/dr'))
snapshot_id = os.environ.get('DR_SNAPSHOT_ID')
if not snapshot_id:
    # derive from latest report
    reports = sorted(output_dir.glob('*.backup_report.json'))
    snapshot_id = reports[-1].name.replace('.backup_report.json', '')

backup = json.loads((output_dir / f"{snapshot_id}.backup_report.json").read_text())
restore = json.loads((output_dir / f"{snapshot_id}.restore_report.json").read_text())
verify = json.loads((output_dir / 'dr_restore_verification.json').read_text())

summary = {
    'backup_artifact_id': snapshot_id,
    'restore_duration_minutes': next(
        (r.get('restore_duration_minutes') for r in verify.get('results', []) if str(r.get('file', '')).endswith('.restore_report.json')),
        None,
    ),
    'row_count_and_checksum_checks': restore.get('integrity_checks', {}),
    'pass_fail': verify.get('status'),
    'targets': {
        'rpo_minutes': next((r.get('target_rpo_minutes') for r in verify.get('results', [])), None),
        'rto_minutes': next((r.get('target_rto_minutes') for r in verify.get('results', [])), None),
    },
}

evidence_out = Path(os.environ.get('DR_EVIDENCE_OUT', 'artifacts/dr/drill_evidence.json'))
evidence_out.parent.mkdir(parents=True, exist_ok=True)
evidence_out.write_text(json.dumps(summary, indent=2, sort_keys=True) + '\n')
print(evidence_out)
PY
