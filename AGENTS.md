# AGENTS.md

## Overview
- This repository is a production-shaped data platform, not a simple CRUD app.
- Repository intent is dual-purpose:
  - Portfolio artifact demonstrating production-style delivery discipline.
  - Reusable reference for future implementation patterns (dbt, API contracts, runbooks, CI governance).
- System shape:
  - FastAPI + PostgreSQL operational API for transactional workloads (`app` schema).
  - Incremental ELT pipeline (`scripts/pipeline/`, `schema/`) that captures deltas into `raw` schema.
  - dbt project (`dbt/`) that builds analytics models in `analytics` schema.
- Schema boundaries are intentional:
  - `public`: baseline Northwind seed dataset (`northwind.sql`) and bootstrap seed state.
  - `app`: OLTP tables used by transactional API writes/reads.
  - `raw`: append-style ingestion + pipeline control tables (`pipeline_runs`, `pipeline_state`).
  - `analytics`: dbt models exposed by analytics API routes.

## Architecture map
- Transactional app/API paths:
  - `app/runtime/main.py`, `app/lifecycle/runtime.py`
  - `app/routes/orders.py`, `app/routes/inventory.py`, `app/routes/write_flow.py`, `app/routes/ops.py`
  - `app/routes/schemas/*`
  - `app/db/repositories/orders.py`, `app/db/repositories/inventory.py`, `app/db/repositories/idempotency.py`, `app/db/repositories/business_audit.py`, `app/db/repositories/customer_scope.py`
- Analytics/dbt paths:
  - `app/routes/analytics.py`, `app/db/repositories/analytics.py`
  - `dbt/models/staging/`, `dbt/models/marts/`, `dbt/tests/`, `dbt_project.yml`
- Pipeline/ELT paths:
  - `scripts/pipeline/run_nightly.py`, `scripts/pipeline/run_backfill_reset.py`, `scripts/pipeline/seed_app.py`, `scripts/pipeline/dbt_precheck_raw.py`
  - `schema/change_capture.py`, `schema/nightly_pipeline.py`
- Database/migration paths:
  - `migrations/versions/`, `migrations/env.py`, `alembic.ini`
  - `northwind.sql` (public seed/baseline dataset)
- Infra/runtime/compose paths:
  - `docker-compose.yaml` (local base), `docker-compose.tools.yaml`, `docker-compose.tools.dev.yaml`, `docker-compose.observability.yaml`
  - `docker-compose.prod.yaml` (production mode)
  - `Makefile`, `.env.local.example`, `.env.prod.example`, `Dockerfile`
- Observability and operations paths:
  - `app/observability/`, `app/middleware/probes.py`
  - `prometheus.yml`, `prometheus/rules/`, `otel-collector-config.yaml`, `alertmanager/alertmanager.yml`
  - `scripts/ops/`, `scripts/security/`, `scripts/network/`, `scripts/dr/`
- Documentation and governance paths:
  - `docs/index.md`, `docs/testing_plan.md`, `docs/production_testing_plan.md`
  - `docs/domains/api/`, `docs/domains/operations/`
  - `scripts/ci/rules/`, `scripts/ci/catalog/`, `.github/workflows/`
- Tests/CI paths:
  - `tests/`, `schema/tests/`
  - `tests/ci/`, `.github/workflows/ci.yml`, `.github/workflows/cd.yml`, `scripts/ci/`

## How to navigate this repo
- Read first before editing:
  1. `README.md` (mode/runtime expectations)
  2. `Makefile` (authoritative commands)
  3. `docs/index.md` and relevant domain docs for the subsystem you are changing.
  4. `docs/assets/architecture/README.md` for architecture map context
  5. Area-specific code + tests for the change you are making.
- Match edit scope to subsystem:
  - API contract/behavior: `app/routes/*`, `app/routes/schemas/*`, `tests/api/*`, `tests/security/*`.
  - DB access/query logic: `app/db/repositories/*`, `tests/db/*`.
  - Pipeline semantics: `schema/*`, `scripts/pipeline/*`, `schema/tests/*`, `tests/runtime/test_nightly_pipeline_runtime_integration.py`.
  - dbt analytics logic: `dbt/models/*`, `dbt/tests/*`, `tests/api/test_analytics_warehouse_integration.py`.
  - Runtime/ops behavior: `app/lifecycle/*`, compose files, `tests/runtime/*`, `tests/ops/*`, `tests/network/*`.

## Change rules / guardrails
- Respect schema boundaries.
  - Do not collapse `analytics` endpoints into direct `app` OLTP queries unless the existing architecture already does so.
  - Keep transactional writes in `app` flows; keep warehouse reads in `analytics`/dbt flows.
- Preserve incremental pipeline guarantees.
  - `schema/change_capture.py` + `schema/nightly_pipeline.py` are watermark + PK-cursor based.
  - Changes must preserve idempotency, resumability, and rerun safety.
  - `run_backfill_reset` is destructive by design; do not broaden destructive scope casually.
- Treat write flows as integrity-critical.
  - `app/routes/write_flow.py` + idempotency/audit repositories enforce conflict/replay handling and audit signals.
  - Do not remove or bypass idempotency checks, optimistic locking (`If-Match`), or audit writes without explicit requirement.
- Health/readiness/observability are first-class.
  - Do not remove/degrade `/health`, `/ready`, metrics/tracing, or route policy enforcement to “simplify” runtime.
- Respect environment separation.
  - Local/developer runtime: `docker-compose.yaml` (+ tooling/observability overlays in `docker-compose.tools*.yaml` and `docker-compose.observability.yaml`).
  - Production mode runtime: `docker-compose.prod.yaml` with stricter env invariants, ingress/TLS, redis-backed limits.
  - Runtime env files are `.env.local` / `.env.prod`, typically created from `.env.local.example` / `.env.prod.example`.
  - Do not copy local shortcuts into production config.
- Treat docs as operational contracts when CI/governance checks depend on them.
  - Files under `docs/domains/api/` and `docs/domains/operations/` are validated by CI rules.
  - Prefer updating linked docs + tests together instead of deleting/renaming paths.
- Migration discipline.
  - Schema changes require Alembic migrations in `migrations/versions/` and related tests.
- Apply DRY deliberately.
  - Prefer reusing existing domain/repository utilities over duplicating logic in routes, scripts, or tests.
  - If duplication appears in integrity-critical paths (idempotency, optimistic locking, watermark handling), extract shared logic at the existing layer rather than creating cross-layer wrappers.
  - Allow intentional duplication only when it preserves subsystem isolation or contract clarity (for example, API-contract tests that pin explicit payloads).
  - Any new helper must replace real duplication and keep behavior unchanged.

## Validation checklist
- Baseline code quality:
  - `make preflight-local`
  - `make lint`
  - `make typecheck`
- Fast targeted tests (pick by change surface):
  - Transactional API/write path:
    - `pytest -q tests/api/test_orders_api_integration.py tests/security/test_idempotency_write_families.py tests/db/test_orders_repository_integration.py`
  - Analytics API/dbt-facing reads:
    - `pytest -q tests/api/test_analytics_warehouse_integration.py tests/api/test_analytics_pagination.py`
  - Pipeline/incremental behavior:
    - `pytest -q schema/tests tests/runtime/test_nightly_pipeline_runtime_integration.py tests/runtime/test_run_nightly_watermarks.py`
  - Runtime/readiness/observability:
    - `pytest -q tests/runtime/test_shutdown_and_logging.py tests/ops/test_observability_integration.py tests/network/test_rate_limit_backend.py`
- If DB/dbt/pipeline logic changed, run integration flow:
  - `make seed`
  - `make dbt-precheck-raw`
  - `make dbt-run`
  - `make dbt-test`
- For end-to-end local verification:
  - `make testing_plan_run_all`
- For production mode verification when touching prod runtime/compose/ops contracts:
  - `make preflight-production`
  - `make testing_plan_run_all_production`

## Common workflows
- Bring up local stack:
  - `make up` (core local services)
  - `make up-full-local` (full local + observability/tooling)
- Bring up production mode stack:
  - `make up-full-production`
- Seed and run nightly pipeline:
  - `make seed`
  - `make nightly`
- Backfill flow:
  - `make nightly-backfill START_DATE=YYYY-MM-DD END_DATE=YYYY-MM-DD`
  - Optional destructive reset first:
    - `make nightly-backfill-reset START_DATE=YYYY-MM-DD END_DATE=YYYY-MM-DD [RESET_PIPELINE_STATE=true]`
- dbt-only workflow (services must be up):
  - `make dbt-precheck-raw`
  - `make dbt-run`
  - `make dbt-test`
- CI gate parity checks:
  - `make ci-gates-all`
  - `make ci-gate GATE=<gate_name>`

## Notes for agents
- Keep edits minimal and subsystem-local; avoid cross-layer refactors unless required by the task.
- Before editing, locate existing tests in the same subsystem and extend them instead of creating disconnected tests.
- If changing API behavior/contracts, check:
  - `tests/api/test_api_contract_runtime.py`
  - `tests/api/test_api_reference_baseline.py`
  - `docs/domains/api/openapi-baseline.json`
- If changing runtime invariants/config, check:
  - `app/core/config.py`, `app/lifecycle/runtime.py`, `.env.local.example`, `.env.prod.example`, and CI guards in `scripts/ci/rules/`.
- If changing compose/ops/security settings, validate with the relevant `tests/ops/*`, `tests/network/*`, and production testing plan scripts.
