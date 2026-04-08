# Scripts Operator Index

This document is the canonical operator entrypoint for `scripts/`.

## Shell policy (Linux)

- Default shell for `.sh` scripts is `#!/usr/bin/env bash`.
- Use strict mode in executable scripts: `set -euo pipefail`.
- Shared helpers live in `scripts/lib/shell/common.sh` and are the required source for scripts under:
  - `scripts/ci/`
  - `scripts/ops/`
  - `scripts/security/`
- Use strict POSIX `sh` only when runtime constraints require it (pgAdmin container entrypoint fragments).

## Runtime/tools/env requirements

Required tools by workflow:

- Common shell scripts: `bash`, `coreutils` (`mktemp`, `sed`, `diff`, `date`).
- CI rules/gates: `python` (project venv/interpreter), plus rule-specific tools.
- Lockfile workflows: pre-provisioned `pip-compile` from `pip-tools` (no runtime installation inside CI scripts).
- Alert pipeline verification: `curl`, `jq`.
- Firewall workflows: `python3` (CIDR validation), `ufw`, `iptables`, `ss` with host-level privileges.

Common environment variables:

- `DATABASE_URL` for ETL/nightly verification wrappers.
- `PROJECT_DATABASE_NAME` for local/compose DB context; keep this aligned with `DATABASE_URL` when running dbt targets.
- `INGEST_TIMEOUT_SECS` to set the effective `make dbt-bootstrap` ingestion timeout for the current run.
- `BOOTSTRAP_INGEST_TIMEOUT_SECS` fallback ingestion timeout for `make dbt-bootstrap` when `INGEST_TIMEOUT_SECS` is unset.
- `NORTHWIND_FW_STATE_DIR`, `FIREWALL_SCOPE`, `API_ALLOWED_CIDRS`, `API_PORT`, `DB_PORT` (and optional `PGADMIN_*` only when `FIREWALL_SCOPE=full`) for firewall workflows.

## Preferred top-level wrappers

Use wrappers as the preferred operator interface. For a quick full local/dev verification run, use `make testing_plan_run_all`. Do not treat that wrapper as a production validation command.
Before running local host-side wrappers/tests, bootstrap the repo-local Python environment with `make venv-bootstrap` (required by local wrappers).

- `make ci-gate GATE=<gate_name>`
- `make ci-gates-all`
- `make lock-generate`
- `make lock-verify`
- `make alert-pipeline-verify ALERTMANAGER_URL=<url> EXPECTED_RECEIVERS=<r1,r2>`
- `make firewall-apply [FIREWALL_SCOPE=api-only API_ALLOWED_CIDRS=...]`
- `make firewall-rollback`
- `make nightly-verify RUN_DATE=YYYY-MM-DD DATABASE_URL=...`
- `make test-targeted-integration` for the canonical local/CI targeted integration suites (auto-starts `db`/`redis`, wires `TEST_DATABASE_URL` and `DATABASE_URL`, and runs the standard four pytest groups).
- `make testing_plan_run_all [TESTING_PLAN_ARGS="..."]` as the preferred operator entrypoint for the end-to-end local/dev testing-plan wrapper; it delegates to `./scripts/ops/run_testing_plan_all.sh`, which sources `.env.local` by default into the shell and also passes `--env-file` to every Compose invocation. Main optional modes include historical backfill, single-run bootstrap, firewall, observability, ordered-tests, and failure-drills. Use deployment scripts and production docs for staging/production validation instead.
- `export PROJECT_DATABASE_NAME=... && export DATABASE_URL=...` before `make dbt-precheck-raw`, `make dbt-run`, `make dbt-test`, or `make dbt-bootstrap`.
- For slow cold-start bootstrap, prefix `make dbt-bootstrap` with `INGEST_TIMEOUT_SECS=<seconds>` (or `BOOTSTRAP_INGEST_TIMEOUT_SECS=<seconds>`).
- For historical ingestion replay into `raw.*` without running dbt each iteration, use `make nightly-backfill START_DATE=YYYY-MM-DD END_DATE=YYYY-MM-DD`.
- Optional forced replay window: add `WATERMARK_OVERRIDE_START=<ISO timestamp>` (and optional `WATERMARK_OVERRIDE_TABLES=...`) to `make nightly-backfill`.
- For destructive cleanup of all nightly raw partitions before a separate replay, use `make nightly-backfill-reset START_DATE=YYYY-MM-DD END_DATE=YYYY-MM-DD [RESET_PIPELINE_STATE=true]`.

Low-level scripts remain directly callable when needed.

## Operational procedure boundaries
- Use this document for script cataloging and invocation syntax only.
- For incident/runbook procedures (auth outage, rollback, readiness, db outage, alerting), use [`docs/domains/operations/runbooks/index.md`](../docs/domains/operations/runbooks/index.md).
- For staged validation/test execution order and drills, use [`docs/domains/operations/testing_matrix.md`](../docs/domains/operations/testing_matrix.md).


## Directory map

- `pipeline/`: nightly orchestration and app/raw bootstrap entrypoints.
- `dbt/`: dbt CLI wrappers and stream helpers.
- `pgadmin/`: pgAdmin shared-mode/runtime guardrail scripts.
- `deploy/`: deployment helper scripts.
- `ci/`: deterministic CI gate drivers, policies, and repository checks.
- `ops/`: operational verification scripts (alerting pipeline smoke checks, failure drills, ordered test execution, and end-to-end local/dev testing-plan wrappers).
- `security/`: host/network security operations (firewall policy print/apply/rollback).
- `network/`: connectivity verification wrappers for ingress/ACL checks.
- `dr/`: backup and restore drill utilities.
- `etl/`: ETL runtime and nightly verification utilities.
- `load/`: load/performance test runners.

## Script index (one-line purpose)

### `scripts/pipeline/`

- `run_nightly.py`: orchestrate incremental extract/load; optional dbt run/test stage.
- `run_backfill_reset.py`: delete all nightly raw `run_date` partitions for an inclusive range and optionally rewind matching pipeline_state watermarks.
- `seed_app.py`: seed/sync `app` schema reference data and reset watermarks.
- `check_raw_relations.py`: verify required raw relations exist before dbt.
- `dbt_precheck_raw.py`: run raw precheck, bootstrap nightly on failure, and recheck.

### `scripts/dbt/`

- `dbt_stream.sh`: line-buffered dbt command wrapper with strict exit-code propagation.

### `scripts/pgadmin/`

- `pgadmin_shared_guard.sh`: fail startup in shared mode for unsafe/default pgAdmin credentials/cookie settings.
- `pgadmin_tls_preflight.py`: **single source of truth** for TLS path validation/remediation.
- `pgadmin_tls_preflight.sh`: thin shell delegator that executes the Python preflight and exports resolved env vars.
- `render_pgadmin_acl.py`: render pgAdmin edge ACL include config from CIDR environment variables.

### `scripts/deploy/`

- `deploy_staging.sh`: rollout helper for Kubernetes image updates.
  - Owner/contact: Platform operations (`#platform-ops` / on-call runbook owner).
  - Invocation context: externally-triggered CI/CD environments with `kubectl` access and the required `REGISTRY`, `IMAGE_NAME`, `IMAGE_TAG`, `K8S_NAMESPACE`, `K8S_DEPLOYMENT`, and `K8S_CONTAINER` env vars.

### `scripts/ci/`

- `check_pr_template_duplicates.sh`: fail CI when duplicate PR template names differ only by casing.
- `validate_pr_review_fields.sh`: enforce required PR review metadata/checklist fields.
- `generate_requirements_lock.sh`: generate deterministic `requirements.lock` from `requirements.txt`.
- `verify_requirements_lock.sh`: verify committed lockfile matches generated output.
- `gates.py`: run one CI gate or all gates from the rule catalog.
- `rule_catalog.py`: load and validate declarative CI rule catalog into `RuleSpec` objects.
- `rules/check_shell_script_policy.py`: enforce shell shebang + helper adoption policy for CI/ops/security scripts.
- `rules/check_rule_catalog_integrity.py`: validate rule catalog schema/integrity deterministically.

## Usage examples

```bash
# Run one CI gate or all gates
make ci-gate GATE=gate_repo_hygiene
make ci-gates-all

# Regenerate and verify dependency lockfile
make lock-generate
make lock-verify

# Verify alert delivery route
make alert-pipeline-verify \
  ALERTMANAGER_URL=https://alertmanager.example.com \
  EXPECTED_RECEIVERS=platform-pager

# Preview, apply, or rollback firewall policy
scripts/security/apply_firewall_policy.sh print
make firewall-apply FIREWALL_SCOPE=api-only API_ALLOWED_CIDRS=10.230.56.0/24
make firewall-rollback

# Deterministic ingress policy verification
# Same-host workflow (recommended default): proves listener + allowed path and skips local disallowed checks.
export API_ALLOWED_CIDRS=10.230.56.0/24
export API_LAN_HOST=10.230.56.12
export API_PROTECTED_PATH=/api/v1/protected/ping
export API_INGRESS_TEST_KEY=local-dev-api-key
export API_REQUIRE_DISALLOWED_SOURCE=false
scripts/network/verify_api_ingress_policy.sh

# Remote-target workflow from a second device or other true remote path: requires allowed + disallowed evaluation.
export API_ALLOWED_CIDRS=10.230.56.0/24
export API_LAN_HOST=10.230.56.12
export API_PROTECTED_PATH=/api/v1/protected/ping
export API_INGRESS_TEST_KEY=local-dev-api-key
scripts/network/verify_api_ingress_policy.sh

# Forced same-host diagnostic override: every source IP must already be assigned to a local interface on this machine.
# HTTP 200 from the forced local disallowed probe can be a topology artifact rather than blocked-client evidence.
# scripts/network/verify_api_ingress_policy.sh --host 10.230.56.12 --allowed-source <local-interface-ip-inside-10.230.56.0/24> --disallowed-source <local-interface-ip-outside-10.230.56.0/24> --force-local-disallowed-check --api-protected-path /api/v1/protected/ping --api-key local-dev-api-key

# Verify nightly data-quality outcomes
make nightly-verify RUN_DATE=2026-03-10 DATABASE_URL=postgresql://user:pass@host/db

# Destructive raw partition reset without pipeline_state reset.
# Deletes all nightly raw tables for the inclusive run_date range.
make nightly-backfill-reset \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-12

# Destructive reset with pipeline_state rewind back to the window start.
make nightly-backfill-reset \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-10 \
  RESET_PIPELINE_STATE=true

# Recommended full operator sequence: reset, replay, then dbt.
make nightly-backfill-reset \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-12 \
  RESET_PIPELINE_STATE=true \
  RESET_WATERMARK_TO=2026-03-10T00:00:00Z
make nightly-backfill \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-12
make dbt-run

# Staging deploy helper
make deploy-staging \
  REGISTRY=registry.example.com \
  IMAGE_NAME=northwind/api \
  IMAGE_TAG=sha-abc123 \
  K8S_NAMESPACE=staging \
  K8S_DEPLOYMENT=northwind-api \
  K8S_CONTAINER=api
```

## Destructive backfill-reset semantics

- `make nightly-backfill` remains append/replay-only. It does not delete existing raw rows.
- `make dbt-run` is unchanged. Run it after `make nightly-backfill` completes.
- `make nightly-backfill-reset` is destructive and opt-in. It deletes rows from all configured nightly `raw.*` tables where `run_date` is inside the inclusive `START_DATE..END_DATE` range.
- Replacement scope is keyed only by raw `run_date` partitions. This workflow does **not** delete by source `updated_at` window.
- The workflow prints the exact delete predicates before issuing any `DELETE`, for example `DELETE FROM raw.orders WHERE run_date BETWEEN DATE '2026-03-10' AND DATE '2026-03-12'`.
- When `RESET_PIPELINE_STATE=true`, only the `raw.pipeline_state` rows mapped to the nightly source tables are rewound. By default the watermark is reset to `START_DATET00:00:00Z`; `RESET_WATERMARK_TO=<ISO timestamp>` can override that target.
- `RESET_PIPELINE_STATE=true` matters when you plan to refill the window afterward with `make nightly-backfill`: deleting raw rows alone does not move incremental watermarks backward, so replay can miss the deleted range unless the matching pipeline state is also rewound.
- Delete and optional pipeline-state reset run in a single transaction. If either step fails, the transaction is rolled back and the command exits with an error.
- `make nightly-backfill-reset` does not replay ingestion and does not run dbt. The intended follow-up sequence is `make nightly-backfill ...` and then `make dbt-run`.
