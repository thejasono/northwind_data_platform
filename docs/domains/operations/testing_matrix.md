# Testing Matrix (Phase 1 Operational Validation)

This matrix is the operational source of truth for what runs locally, in CI, and in staging for Phase 1.

## 1) Test suites by type, target, and dependencies

| Suite type | Primary scope | Local command | CI command/job | Staging command/target | Required dependencies |
| --- | --- | --- | --- | --- | --- |
| Unit | Pure app logic, auth, middleware contracts, lifecycle guards without external infra | `pytest -ra tests/api/test_auth_and_rate_limiting.py tests/api/test_api_contract_runtime.py tests/runtime/test_shutdown_and_logging.py tests/api/test_api_reference_baseline.py tests/network/test_rate_limit_backend.py` | `.github/workflows/ci.yml` → `unit-tests` | Optional smoke-only rerun when debugging release regressions | Python + pip deps only |
| Integration | API + DB behavior, warehouse parity, runtime pipeline orchestration, and Redis rate-limit backend round-trips | `make test-targeted-integration` | `.github/workflows/ci.yml` → `integration-and-dbt` (`make test-targeted-integration`) | Mirror the canonical targeted-integration suite composition for staging rehearsals | Postgres, Redis, dbt CLI for warehouse-prepared checks |
| Contract | API schema/reference and route policy/auth behavior guarantees | `pytest -ra tests/api/test_api_contract_runtime.py tests/api/test_api_reference_baseline.py tests/api/test_api_versioning.py tests/api/test_api_validation.py` | `.github/workflows/ci.yml` → `unit-tests` and `python-tests-full` | Run as pre-release gate in staging deploy pipeline | Python + optionally Postgres for app boot paths |
| Migration | Alembic upgrade/downgrade integrity and schema-graph checks | `alembic upgrade head && alembic downgrade -1 && alembic upgrade head && python scripts/ci/check_alembic_down_revisions.py migrations/versions` | `.github/workflows/ci.yml` → `integration-and-dbt` | Run before staging cutover and after rollback rehearsal | Postgres |
| E2E | Full API + nightly pipeline execution path with dbt transform/test gate | `make seed && pytest -ra tests/runtime/test_nightly_pipeline_runtime_integration.py::test_pipeline_runs_dbt_gate tests/api/test_orders_api_integration.py tests/api/test_analytics_warehouse_integration.py` | `.github/workflows/ci.yml` → `integration-and-dbt` (+ dbt deps/run/test) | Staging smoke with production mode settings | Postgres, dbt CLI, Redis (for rate-limit backend path) |
| Load/Concurrency | Rate-limit contention and DB retry/circuit-breaker under pressure | `python scripts/load/run_api_load_tests.py --output load-artifacts/api-load-baseline-local.json --enforce-budgets` | `.github/workflows/ci.yml` → `api-load-tests` | Same script, against staging endpoint/dependencies where possible | Python + Postgres + Redis for full-fidelity runs |

## 2) Environment dependency requirements

| Dependency | Local | CI | Staging |
| --- | --- | --- | --- |
| Postgres | `docker compose up -d db` (port `55432`) | Provisioned via `docker compose up -d db` in CI jobs | Managed service / staging cluster |
| Redis | `docker compose up -d redis` (internal-only; no host bind) | Provisioned via `docker compose up -d redis` in integration + load jobs | Managed service / staging cache |
| OTEL collector | Optional for local integration checks | Optional; OTEL tests remain opt-in (`ENABLE_OTEL_TESTS=1`) | Required when validating telemetry and incident workflows |

## 3) CI hard-gate expectations for Phase 1

1. `unit-tests` passes on Python 3.10 and 3.11.
2. `python-tests-full` passes against provisioned Postgres + Redis.
3. `integration-and-dbt` passes (migrations, integration, dbt deps/run/test).
4. `api-load-tests` publishes baseline metrics artifact.
5. Gate approval requires two consecutive green CI runs with artifacts retained.

## 4) Load baseline artifacts

- Canonical path: `load-artifacts/api-load-baseline-<run-id>.json`
- Artifact contents:
  - profile name (`load`, `stress`, `soak`)
  - weighted route-mix assumptions
  - aggregate throughput and latency p50/p95/p99 (ms)
  - aggregate error/timeout/429 rates
  - per-route throughput, p95/p99 latency, error rate, timeout rate, and 429 behavior

## 5) Skip policy

- Test skips are allowed only when explicitly documented and non-gating.
- Redis integration tests skip only when `RATE_LIMIT_REDIS_DSN` is absent; CI sets this variable and therefore must not skip.
- OTEL integration tests remain optional unless explicitly enabled in CI by setting `ENABLE_OTEL_TESTS=1`.

## 6) Local Redis exposure modes

- Default mode: Redis is internal-only in `docker-compose.yaml` and reachable by Compose DNS (`redis:6379`) from app containers.
- Optional host access mode (for host-side tooling):
  ```bash
  docker compose -f docker-compose.yaml -f docker-compose.dev.yaml up -d
  ```
  This binds Redis to `127.0.0.1:${REDIS_HOST_PORT:-56379}`.
- Windows troubleshooting: if the host bind fails, set `REDIS_HOST_PORT` to a different value outside excluded port ranges, then rerun the command.

## 7) CI semantic checkers: coverage limits

- `scripts/ci/check_transport_policy.py`
  - Catches: missing normative transport clauses and missing required transport tests.
  - Does not catch: runtime ingress/WAF behavior in real infrastructure.
- `scripts/ci/check_security_audit_events.py`
  - Catches: invalid `EventType`, missing required fields, obvious secret/header literals in audit payloads.
  - Does not catch: dynamically assembled values at runtime.
- `scripts/ci/check_capacity_alert_mapping.py`
  - Catches: missing saturation mappings, missing alert rules, missing runbook references.
  - Does not catch: alert threshold quality/firing correctness.
- `scripts/ci/check_release_governance.py`
  - Catches: deployment workflow/environment gating structure mismatches.
  - Does not catch: downstream cluster rollout correctness.


## 8) Branch-protection required CI jobs (auditable names)

- `build`
- `lint`
- `unit-tests`
- `integration-and-dbt`
- `python-tests-full`
- `api-load-tests`
- `production-readiness-hard-gate`
  - includes: `python scripts/ci/check_tenant_guardrails.py`
  - includes: `python scripts/ci/check_write_idempotency_policy.py`
  - includes: `python scripts/ci/generate_runtime_openapi.py --output artifacts/openapi-current.json`
  - includes: `python scripts/ci/check_openapi_breaking_changes.py --baseline docs/domains/api/openapi-baseline.json --current artifacts/openapi-current.json --approval-file docs/domains/api/breaking-change-approvals.txt`
  - includes: `python scripts/ci/check_operations_readiness.py`
- `scheduled-check-simulation`
- `required-status-checks`
