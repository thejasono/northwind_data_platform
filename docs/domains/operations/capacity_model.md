# Capacity model and enforceable budgets

## Production API worker sizing baseline

`docker-compose.prod.yaml` runs the API as multi-process uvicorn and exposes the process controls as environment variables:

- `API_WORKER_COUNT` (default `2`)
- `API_GRACEFUL_TIMEOUT_SECONDS` (default `30`)
- `API_KEEPALIVE_TIMEOUT_SECONDS` (default `5`)
- `API_MAX_REQUESTS` (default `2000`)

Baseline sizing for the current production compose resource envelope (`api` limit `1 vCPU`, `512MiB`) is **2 workers**. Start there unless profiling shows sustained CPU saturation with low memory pressure.

### Tuning procedure

1. Fix route-mix profile (`load`, `stress`, or `soak`) and hold DB/downstream topology constant.
2. Sweep one variable at a time in this order:
   - `API_WORKER_COUNT` (2 -> 3 -> 4)
   - `API_MAX_REQUESTS` (1000 -> 2000 -> 5000)
   - `API_KEEPALIVE_TIMEOUT_SECONDS` (3 -> 5 -> 10)
   - `API_GRACEFUL_TIMEOUT_SECONDS` (15 -> 30 -> 45)
3. For each candidate, run:
   - `python scripts/load/run_api_load_tests.py --output <artifact>.json`
   - `python scripts/ci/check_performance_thresholds.py --artifact <artifact>.json`
4. Accept a candidate only if all aggregate and critical-route budgets pass and readiness failure alerts remain flat.
5. If workers increase p95/p99 but error/timeout rates worsen, revert worker count and investigate DB pool limits before further API-level tuning.

## Route-mix assumptions (API benchmark gate)

The capacity gate uses `scripts/load/run_api_load_tests.py` with weighted route mixes for three profiles. These entries are business analytics API routes, not observability metrics endpoints:

- **load**: `/api/v1/orders` 34%, `/api/v1/inventory/levels` 25%, `/api/v1/analytics/daily-revenue` 16%, `/api/v1/analytics/inventory-risk` 10%, `/api/v1/inventory/movements` 10%, `/api/v1/protected/ping` 5%.
- **stress**: `/api/v1/orders` 26%, `/api/v1/inventory/levels` 18%, `/api/v1/analytics/daily-revenue` 20%, `/api/v1/analytics/inventory-risk` 14%, `/api/v1/inventory/movements` 18%, `/api/v1/protected/ping` 4%.
- **soak**: `/api/v1/orders` 30%, `/api/v1/inventory/levels` 23%, `/api/v1/analytics/daily-revenue` 18%, `/api/v1/analytics/inventory-risk` 13%, `/api/v1/inventory/movements` 12%, `/api/v1/protected/ping` 4%.

`/api/v1/protected/ping` is retained as a low-cost control path and is intentionally non-dominant.

## Profile pass/fail criteria

A profile fails if any aggregate or critical-route budget is violated.

### Aggregate budgets

| Profile | Throughput min (rps) | p95 max (ms) | p99 max (ms) | Error rate max | Timeout rate max |
| --- | ---: | ---: | ---: | ---: | ---: |
| load | 1800 | 150 | 260 | 0.015 | 0.008 |
| stress | 1500 | 190 | 350 | 0.025 | 0.015 |
| soak | 1200 | 170 | 300 | 0.020 | 0.012 |

### Critical-route budgets

- `/api/v1/orders`: p95 and error-rate budgets.
- `/api/v1/inventory/movements` (authenticated write route): p95 and timeout-rate budgets.
- `/api/v1/analytics/daily-revenue`: p99 budget.

## Saturation indicators and alert linkage

| Saturation class | Indicator | Prometheus alert(s) | Rule file | Runbook reference |
| --- | --- | --- | --- | --- |
| API latency saturation | p95/p99 above budget for 15m | `ApiLatencyP95High`, `ApiLatencyP99High` | `prometheus/rules/api_slo_alerts.yml` | `docs/domains/operations/runbooks/index.md#capacity-budget-response-thresholds` |
| API error budget burn | 5xx ratio sustained above target | `ApiHighErrorRate` | `prometheus/rules/api_slo_alerts.yml` | `docs/domains/operations/runbooks/index.md#capacity-budget-response-thresholds` |
| Readiness/dependency saturation | readiness and DB failures rising | `ApiReadinessFailuresHigh`, `ApiDependencyFailuresHigh` | `prometheus/rules/readiness_db_alerts.yml` | `docs/domains/operations/runbooks/index.md#capacity-budget-response-thresholds` |
| Rate-limit backend degradation | fallback/error counters increasing | `RedisRateLimitBackendErrorsHigh`, `RedisRateLimitBackendFallbackDetected` | `prometheus/rules/rate_limit_backend_alerts.yml` | `docs/domains/operations/runbooks/index.md#redis-backend-degradation-fallback-alerts` |

## CI enforcement

- `python scripts/load/run_api_load_tests.py --output load-artifacts/api-load-baseline-ci.json`
- `python scripts/ci/check_performance_thresholds.py --artifact load-artifacts/api-load-baseline-ci.json`
- `python scripts/ci/check_capacity_alert_mapping.py`

Both checks run in default CI path and fail hard on missing mappings or budget violations.


Route-level thresholds are sourced from `scripts/ci/performance_thresholds.json` (machine-readable) and evaluated independently from load generation by `scripts/ci/check_performance_thresholds.py`.
