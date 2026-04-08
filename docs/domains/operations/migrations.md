# Alembic migrations (canonical production rollback policy)

**Owner:** Platform Data Team  
**Tier:** T1-required  
**Last reviewed:** 2026-03-11  
**Review cadence:** 90 days

## Policy
This repository uses a **single canonical Alembic chain** in `migrations/versions` via `alembic.ini`.
Production migrations must remain rollback-capable:

- Every migration must provide executable `downgrade()` logic, **or**
- include an explicit `ROLLBACK_EXEMPT: <rationale>` marker when rollback is intentionally impossible.

CI enforces rollback policy via `python scripts/ci/check_migration_rollback_policy.py`.

## Breaking migration-history rewrite (0005)
The `0005` migration history was rewritten from a phased rollout into a single revision.
This is a **breaking migration-history change**.

Mandatory preconditions before rollout:
- Confirm **all** environments (local/dev/staging/prod clones) can be hard-reset.
- Freeze deploys and communicate a migration-history rewrite window.
- Record this rewrite in release notes and runbook entries.

Hard safety rule:
- Do **not** apply old and new migration histories to the same persistent database.
- Any database that previously applied phased `0005_*` revisions must be reset before applying this chain.

## Canonical chain
The canonical linear chain is:
- `0001_baseline_core_schema`
- `0002_app_updated_at_triggers`
- `0003_pipeline_state_last_run_fk`
- `0004_permissions`
- `0005_retention_archive`
- `0006_idempotency_keys`
- `0007_business_mutation_audit`
- `0008_business_mutation_immut`
- `0009_api_key_table`

`0003_pipeline_state_last_run_fk` defines:
`raw.pipeline_state.last_run_id -> raw.pipeline_runs(run_id) ON DELETE SET NULL`,
with orphan cleanup and immediate `VALIDATE CONSTRAINT` in the same revision.

## 0005 consolidated retention/archive behavior
`0005_retention_archive` encodes final-state behavior only:
- archive schema artifacts are created,
- raw retention tables are converted to partitioned parents,
- parity checks (count + checksum) are executed before cutover,
- temporary swap artifacts are removed in the same revision.

No phased transitional revisions remain in the canonical chain.

## Production rollback expectations
Before applying to production:
- Validate `alembic upgrade head` in a staging-like environment.
- Validate at least one-step rollback (`alembic downgrade -1`) for the release candidate.
- Record rollback evidence in release artifacts and runbook notes.

During incidents:
- If post-migration checks fail, downgrade to last known-good revision per runbook.
- If downgrade is exempt for a migration, execute documented mitigation and recovery steps.

Rollback examples:
```bash
alembic downgrade -1
alembic downgrade 0004_permissions
```

## Required action for rewritten-history environments
For any database that used the phased `0005_retention_archive_*` revisions:

```bash
# reset database first (drop/recreate)
alembic upgrade head
```

In-place migration from old `0005` history to this rewritten chain is unsupported.

## Graph integrity checks
CI enforces:
- no dangling `down_revision` references,
- exactly one head,
- resolvable `alembic history`.

## Revision ID length guard
CI/test checks enforce `revision` value length `<= 32` chars for all files in `migrations/versions` to avoid `alembic_version.version_num` overflow.

## Note on `DATABASE_URL` behavior
`migrations/env.py` keeps the same behavior: `DATABASE_URL` overrides `sqlalchemy.url` from Alembic config when set.
