# Data safety targets and restore runbook


## Owner
Platform Operations

## Escalation path
Primary: Platform on-call. Secondary: SRE duty manager.

## Detection signals
CI gate failures, production alerts, and operator reports for this workflow.

## First-response commands
- `ENV=local DATABASE_URL=postgresql://postgres:postgres@localhost:5432/northwind PYTHONPATH=. python scripts/ci/gates.py gate_runtime_contracts`
- `ENV=local DATABASE_URL=postgresql://postgres:postgres@localhost:5432/northwind PYTHONPATH=. python scripts/ci/gates.py gate_security_baseline`

## Mitigation steps
1. Contain impact by pausing deploy/promote actions.
2. Capture failing command output and relevant logs/artifacts.
3. Apply documented remediation in this runbook and re-run validation.

## Post-incident follow-up template
- Incident ID:
- Start/end time (UTC):
- Customer impact summary:
- Root cause:
- Corrective actions:
- Owner and due dates:

**Owner:** Platform Operations  
**Tier:** T1-required  
**Last reviewed:** 2026-03-09  
**Review cadence:** 60 days

- Owner: Data platform SRE
- Escalation path: DBA on-call -> Infrastructure lead
- Detection signals: backup job failures, restore checksum mismatch, sustained recovery KPI drift
- First-response commands: run latest backup status check, trigger checksum verification, execute staging restore smoke
- Mitigation steps: isolate failing backup pipeline, run validated fallback snapshot, restore service from last known-good backup
- Post-incident follow-up template: incident timeline, root cause, control updates, and backup cadence remediation

## Targets
- RPO: 15 minutes for operational write-path tables (for example, order/event headers, line items, inventory movements, idempotency keys).
- RTO: 60 minutes for full API write-path restoration.

## Reproducible backup command sequence
1. Export source and restore DSNs (non-prod rehearsal):
   ```bash
   export DR_SOURCE_DSN="postgresql://postgres:postgres@localhost:55432/${PROJECT_DATABASE_NAME}"
   export DR_TARGET_ADMIN_DSN='postgresql://postgres:postgres@localhost:55432/postgres'
   ```
2. Create immutable logical snapshot and checksum manifest:
   ```bash
   python scripts/dr/backup_snapshot.py \
     --source-dsn "$DR_SOURCE_DSN" \
     --output-dir artifacts/dr \
     --snapshot-id snapshot-$(date -u +%Y%m%dT%H%M%SZ)
   ```
3. Restore snapshot into isolated target DB and run integrity checks:
   ```bash
   python scripts/dr/restore_snapshot.py \
     --backup-report artifacts/dr/<snapshot_id>.backup_report.json \
     --target-admin-dsn "$DR_TARGET_ADMIN_DSN" \
     --output-dir artifacts/dr
   ```
4. Verify evidence against RPO/RTO contract:
   ```bash
   python scripts/dr/verify_restore_drill.py \
     --artifact-dir artifacts/dr \
     --targets-doc docs/domains/operations/rpo-rto-and-restore.md \
     --output artifacts/dr_restore_verification.json
   ```

## Expected artifacts
- `artifacts/dr/<snapshot_id>/<snapshot_id>.dump`: pg_dump custom-format backup artifact.
- `artifacts/dr/<snapshot_id>.backup_report.json`: backup metadata, file checksums, combined checksum, recovery checkpoint timestamp.
- `artifacts/dr/<snapshot_id>.restore_report.json`: isolated restore target, per-table integrity metrics for operational write-path tables, and pass/fail result.
- `artifacts/dr_restore_verification.json`: verifier output with RPO/RTO compliance status and detailed failures (if any).

## CI/staging migration safety
- CI gate verifies migration policy via `python scripts/ci/check_migration_rollback_policy.py`.
- CI heavy path job includes a non-prod DR rehearsal sequence:
  1. `backup_snapshot.py`
  2. `restore_snapshot.py`
  3. `verify_restore_drill.py`
  4. artifact upload (`dr-rehearsal-<run_id>-<run_attempt>`)
- Staging must run upgrade and safe-forward validation before release tag.

## Restore failure escalation (operator)
1. Declare DR incident and freeze deploy/migration operations.
2. Preserve failed restore artifacts/logs (`*.backup_report.json`, `*.restore_report.json`, verifier output).
3. Re-run restore into a new isolated target DB once; do not overwrite failed evidence.
4. If second attempt fails, escalate to DBA on-call and incident commander; attach checksum and row-count diffs.
5. If RPO/RTO thresholds are breached, classify as severity `SEV-1` and trigger customer-impact communication path.
