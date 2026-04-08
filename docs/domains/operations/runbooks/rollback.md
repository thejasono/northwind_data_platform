# Runbook: rollback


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

**Owner:** Data Platform on-call + release manager  
**Tier:** T1-required  
**Last reviewed:** 2026-03-10  
**Review cadence:** 30 days

- Escalation: Incident commander
- Detection: release KPI regression after deployment
- First response: freeze deploy pipeline, capture logs/metrics snapshot
- Mitigation: execute previous artifact rollback + DB safe-forward/rollback policy
- Follow-up: post-incident report and release checklist update

## Scope and references
- This runbook covers:
  - application artifact rollback,
  - database migration rollback,
  - rollback verification and abort criteria.
- Migration policy and revision-specific details live in `docs/domains/operations/migrations.md` and are authoritative for rollback support/exemptions.

Reference: [`docs/domains/operations/migrations.md`](../migrations.md).


## Rewrite alert: 0005 migration history incompatibility
- `0005` was rewritten as `0005_retention_archive` and is incompatible with prior phased `0005_*` history.
- Do not run rollback/upgrade workflows that mix old and new chains on the same persistent DB.
- If phased `0005_*` history exists in an environment, first hard-reset DB state, then apply canonical history from scratch.

## Preconditions
1. Incident commander has declared rollback and assigned operator + verifier.
2. Last known-good release identifier and Alembic revision are identified.
3. Database backups/PITR checkpoints are confirmed available.
4. Pager/alerts channel is staffed during rollback window.

## Phase 1: Freeze and capture state
1. Stop new rollout actions:
   ```bash
   # example: disable deployment automation / pause rollout pipeline
   # <platform-specific command>
   ```
2. Capture current release + DB state:
   ```bash
   git rev-parse --short HEAD
   alembic current
   alembic heads
   ```
3. Capture baseline health and critical query snapshots before rollback:
   ```bash
   curl -fsS http://<service-host>/health
   curl -fsS http://<service-host>/ready
   psql "$DATABASE_URL" -c "SELECT now();"
   # run service-specific key read/write smoke queries (see Phase 4)
   ```

## Phase 2: Decide rollback path (application only vs app + DB)

### Decision inputs
- Did this release include Alembic migration(s)?
  ```bash
  alembic history -r <last_known_good_rev>:head
  ```
- Are applied migrations rollback-capable or rollback-exempt?
  - Check migration file headers and `downgrade()` implementation.
  - Check for explicit `ROLLBACK_EXEMPT: <rationale>` markers.
  - Use policy in `docs/domains/operations/migrations.md`.

### Branch A: No migration impact (application rollback only)
Use when symptoms are app-code/config related and no incompatible schema/data change was applied.

### Branch B: Migration rollback-capable (application + DB rollback)
Use when release includes rollback-capable migrations and downgrade path is available.

### Branch C: Migration rollback-exempt (application rollback + safe-forward mitigation)
Use when release includes `ROLLBACK_EXEMPT` migrations.
- Do **not** force `alembic downgrade` through exempt revisions.
- Roll back application artifact to last schema-compatible version.
- Apply mitigation/recovery steps documented for that exempt migration in `docs/domains/operations/migrations.md`.
- If mitigation cannot restore service SLOs, escalate to PITR/data-recovery incident procedure.

## Phase 3: Execute rollback

### 3.1 Application rollback (all branches)
1. Deploy last known-good artifact:
   ```bash
   # examples (pick platform-specific command)
   # kubectl set image deployment/<svc> <container>=<image:tag>
   # helm rollback <release> <revision>
   ```
2. Confirm old artifact is running:
   ```bash
   # example
   # kubectl rollout status deployment/<svc> --timeout=5m
   ```

### 3.2 Database rollback (Branch B only)
1. Confirm target revision (typically pre-release revision):
   ```bash
   alembic current
   alembic history -r <target_rev>:head
   ```
2. Run downgrade to target revision:
   ```bash
   alembic downgrade <target_rev>
   ```
   or one-step rollback when appropriate:
   ```bash
   alembic downgrade -1
   ```
3. Re-check revision state:
   ```bash
   alembic current
   ```
4. If downgrade fails midway:
   - stop further schema changes,
   - keep application on rollback-safe mode,
   - escalate immediately to incident commander + DB owner,
   - execute documented recovery for the affected revision (`docs/domains/operations/migrations.md`).

## Phase 4: Verification checkpoints (mandatory)

### 4.1 Health/readiness
Run until stable for 5-10 minutes:
```bash
curl -fsS http://<service-host>/health
curl -fsS http://<service-host>/ready
```
Checkpoint: no failing probes; restart/crash-loop rate returns to baseline.

### 4.2 Key query checks
Run representative critical-path queries (examples):
```bash
psql "$DATABASE_URL" -c "SELECT count(*) FROM raw.orders;"
psql "$DATABASE_URL" -c "SELECT count(*) FROM raw.order_items;"
psql "$DATABASE_URL" -c "SELECT run_id, status FROM raw.pipeline_runs ORDER BY created_at DESC LIMIT 5;"
```
Checkpoint: queries succeed, row-count/order-of-magnitude aligns with pre-incident baseline, and recent pipeline state is coherent.

### 4.3 Alert normalization
Validate that release-related alerts clear and remain clear after rollback:
- error-rate / latency alerts,
- failed job / ingestion alerts,
- DB lock/deadlock/replication alerts.

Checkpoint: alert volume and SLO indicators return to normal operating band.

## Rollback abort criteria (stop and escalate)
Abort rollback workflow and escalate if any of the following occurs:
1. Downgrade hits rollback-exempt revision (`ROLLBACK_EXEMPT`) without an approved mitigation path.
2. Data integrity risk is detected (constraint violations, major row-count loss, or unrecoverable write failures).
3. Health/readiness remains failing >10 minutes after rollback completion.
4. Key query checks fail or diverge materially from baseline.
5. Alerts continue to page at incident-level severity after rollback + stabilization window.

If aborted:
- keep deployment freeze in place,
- preserve logs, SQL output, and timestamps,
- transition to PITR/data-recovery or safe-forward remediation per incident commander.

## Completion criteria
Rollback is complete when all conditions are met:
1. Intended app version is active and stable.
2. Alembic revision equals target rollback revision (or exempt mitigation completed and documented).
3. Health/readiness checks pass continuously during stabilization window.
4. Key query checks pass.
5. Alerting has normalized.
6. Incident timeline includes exact commands executed, outputs, and operator/verifier sign-off.
