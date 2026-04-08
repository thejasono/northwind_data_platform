# Make Targets Reference

This document provides a concise purpose-oriented reference for every `Makefile` target in the repository.

## Recommended Minimal Flows

### Local development (quick path)

```bash
make up-full-local
make seed
make nightly
```

### Local full validation (one-shot)

```bash
make testing_plan_run_all
```

### Production-mode full validation (one-shot)

```bash
make testing_plan_run_all_production
```

## Target Reference

| Target | What it does | Typical use |
|---|---|---|
| `preflight-local` | Validates local env file and required local-mode environment invariants. | Run before local stack commands. |
| `preflight-production` | Validates production env file and production-mode invariants. | Run before production compose commands. |
| `venv-bootstrap` | Creates/updates local virtualenv and installs `requirements-dev.txt`. | First-time local test/lint setup. |
| `ensure-local-venv` | Fails locally if `.venv` is missing (CI bypassed). | Guard step used by test workflows. |
| `up` | Starts core local services: `init`, `db`, `api`, `dbt`, `pgadmin`, `scheduler`. | Fast local runtime without full observability stack. |
| `up-full-local` | Starts full local stack including observability/tooling overlays. | Local dashboard/metrics/tracing validation. |
| `up-full-production` | Starts production-mode compose services with production env file. | Manual production-mode bring-up. |
| `seed` | Loads `northwind.sql`, runs Alembic migrations, then runs `seed_app --force`. | Bootstrap baseline app/raw data and control state. |
| `simulate-day` | Generates deterministic app activity for a specific `RUN_DATE` (defaults to today). | Create incremental app changes before ingestion tests. |
| `nightly` | Runs incremental ingestion (`run_nightly --skip-dbt`) from app to raw. | Standard ingestion-only run. |
| `nightly-backfill` | Replays ingestion for a date range (`START_DATE..END_DATE`) with optional watermark overrides. | Historical replay across multiple days. |
| `nightly-backfill-reset` | Destructively deletes raw partitions for a date range; optional pipeline-state rewind. | Reset a window before replay/backfill. |
| `nightly-verify` | Verifies nightly outcomes for a specific `RUN_DATE` and `DATABASE_URL`. | Post-run validation/diagnostics. |
| `test` | Runs `make seed`, API pytest suite, and dbt tests. | Broad local test pass with seeded data. |
| `test-targeted-integration` | Runs targeted integration suites across API, analytics, pipeline, runtime/ops/network. | Fast high-signal integration coverage. |
| `ordered-test-execution` | Executes curated ordered tests via ops runner script. | Deterministic staged test execution. |
| `testing_plan_run_all` | Runs authoritative one-shot local testing plan wrapper. | End-to-end local validation in one command. |
| `testing_plan_run_all_production` | Runs authoritative one-shot production testing plan wrapper. | End-to-end production-mode validation in one command. |
| `production-db-ready` | Starts core production services and waits for readiness. | First step for manual production-mode flow. |
| `production-migrate` | Runs production-mode migration job (`migrate`). | Apply schema changes in production mode. |
| `production-seed` | Runs production-mode seed bootstrap (restore Northwind source if missing, migrate as needed, then `seed_app --force`). | Initialize baseline `public`/`app`/`raw` seed state in production mode. |
| `production-ingest` | Runs production-mode ingest job (`ingest`). | Incremental pipeline execution in production mode. |
| `production-dbt-run` | Runs production-mode dbt transform job (`dbt_run`). Supports optional range-mode envs: `DBT_RUN_SELECTION_MODE`, `DBT_RANGE_START_DATE`, `DBT_RANGE_END_DATE`. | Build analytics models in production mode. |
| `production-dbt-smoke` | Runs production-mode dbt smoke job (`dbt_smoke`). Supports optional range-mode envs: `DBT_RUN_SELECTION_MODE`, `DBT_RANGE_START_DATE`, `DBT_RANGE_END_DATE`. | Quick dbt health check in production mode. |
| `production-observability-state` | Runs production-mode observability-state job. | Validate/export runtime observability state. |
| `dbt-deps` | Runs `dbt deps` when `dbt/packages.yml` exists; otherwise skips with message. | Install/update dbt package dependencies. |
| `dbt-precheck-target` | Reserved/declared `.PHONY` target with no recipe in the current `Makefile`. | Placeholder only (not an executable workflow target). |
| `dbt-precheck-raw` | Validates required raw relations and auto-bootstrap checks before dbt commands. | Preflight gate before `dbt-run`/`dbt-test`. |
| `dbt-run` | Runs dbt model build (`run`) after precheck and service checks. Supports optional range-mode envs: `DBT_RUN_SELECTION_MODE`, `DBT_RANGE_START_DATE`, `DBT_RANGE_END_DATE`. | Main dbt transformation execution. |
| `dbt-test` | Runs dbt tests after precheck and service checks. Supports optional range-mode envs: `DBT_RUN_SELECTION_MODE`, `DBT_RANGE_START_DATE`, `DBT_RANGE_END_DATE`. | Data/model quality assertions. |
| `dbt-build` | Runs combined dbt build workflow (`build`) after raw precheck. | Unified dbt run+test style execution. |
| `dbt-bootstrap` | Ingest bootstrap (`run_nightly --allow-rerun --skip-dbt`) then dbt run with run vars. | One command to bootstrap raw + build dbt. |
| `dbt-check-binary` | Prints dbt CLI version from compose tooling service. | Confirm dbt binary availability/version. |
| `tooling-validate` | Starts tooling stack, tails scheduler/pgadmin logs, and checks pgadmin HTTP endpoints. | Validate local tooling surfaces quickly. |
| `print-shell` | Prints the shell Make is using and a POSIX check marker. | Debug shell/Make execution environment. |
| `lint` | Runs Ruff lint checks. | Static lint gate. |
| `typecheck` | Runs MyPy type checks. | Static typing gate. |
| `ci-gate` | Runs a specific CI gate (`GATE=<name>`). | Debug/execute one governance gate. |
| `ci-gates-all` | Runs all CI gates. | Full local CI governance parity. |
| `alert-pipeline-verify` | Verifies alert pipeline receiver wiring against Alertmanager. | Alert routing contract checks. |
| `grafana-dashboard-smoke` | Runs trace + Grafana dashboard smoke verification and writes artifacts. | Observability UI/signal smoke test. |
| `lock-generate` | Regenerates dependency lock via CI helper script. | Update lockfile artifacts. |
| `lock-verify` | Verifies dependency lock consistency via CI helper script. | Enforce lockfile integrity. |
| `deps-lock` | Alias-like lock generation path (`generate_requirements_lock.sh`). | Same purpose as lock generation workflow. |
| `deps-lock-verify` | Alias-like lock verification path (`verify_requirements_lock.sh`). | Same purpose as lock verification workflow. |
| `down` | Stops local compose stack, removes volumes, and rolls back firewall policy. | Full local teardown/reset baseline. |
| `firewall-apply` | Applies host firewall policy script. | Operator-invoked network hardening step. |
| `firewall-rollback` | Rolls back firewall policy script. | Revert firewall changes. |
| `clean` | Alias target for local compose teardown with optional dbt artifact cleanup. | Clean local state quickly. |
| `reset` | Alias of `clean` behavior. | Reset local state quickly. |
| `deploy-staging` | Runs staging deployment script. | Manual staging deploy entrypoint. |

## Notes

- `clean` and `reset` share the same recipe block.
- `deps-lock`/`deps-lock-verify` and `lock-generate`/`lock-verify` overlap in purpose, but call different wrapper names.
- Destructive targets include `down`, `clean`, `reset`, and `nightly-backfill-reset`; use carefully.
