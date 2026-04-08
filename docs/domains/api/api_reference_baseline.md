# API Reference Baseline

**Owner:** Platform API Team  
**Tier:** T1-required  
**Last reviewed:** 2026-03-08  
**Review cadence:** 30 days


This document is the long-lived reference baseline for API behavior. Keep it aligned with `app/runtime/main.py` and enforce with tests.

## Route baseline

Route composition is canonical in `app/routes/*` (platform operational + business routes).
Terminology baseline:
- **Business analytics API**: authenticated `/api/v1/analytics/*` routes that return precomputed business aggregates.
- **Observability metrics**: Prometheus scrape targets such as `/metrics` on exporters, OTLP collector URLs such as `/v1/metrics`, and telemetry instruments/counters including `http.server.duration`, `auth_failures_total`, `readiness_failures_total`, `dependency_failures_total`, and `app_lifecycle_events_total`.
- **Operational probes**: `/health` and `/ready`.
- Removed root-level public business aliases such as `/metrics/daily-revenue`, `/metrics/cohort-retention`, and `/metrics/inventory-risk` must return `404 Not Found`.


`app.runtime.main:app` is the canonical ASGI target; `app/routes/*` and `app/routes/schemas/*` are canonical module paths.

OpenAPI generation should target runtime defaults directly:

- `python scripts/ci/generate_runtime_openapi.py --output artifacts/openapi-runtime.json`

## 1) Endpoint contract snapshot

The table below describes the runtime canonical route bundle.

Error payload shape for API errors:

```json
{
  "detail": {
    "code": "<machine_readable_error_code>",
    "message": "<human_readable_message>"
  },
  "request_id": "<uuid>",
  "timestamp": "<ISO-8601>"
}
```

| Method | Path | Auth | Success | Primary error codes | Pagination/contract notes |
| --- | --- | --- | --- | --- | --- |
| GET | `/health` | No | `200` | N/A | **Process liveness only**. Returns `{status, timestamp}` and does not gate dependency traffic readiness. |
| GET | `/ready` | No | `200` when dependency gate is ready | `503` during startup warmup, startup failure, shutdown, or dependency failure | **Dependency readiness gate**. Contract is stateful and returns stable top-level keys (`status`, `state`, `dependencies`, plus status-specific fields). Readiness cache TTL controlled by `READINESS_CACHE_TTL_SECONDS`; response headers include `X-Readiness-Cache`, `X-Readiness-Checked-At`, and `X-Readiness-Expires-At`. |
| GET | `/api/v1/protected/ping` | Yes (`read`) | `200` | `401`, `413`, `429` | Returns `{status}`. |
| GET | `/api/v1/orders` | Yes (`read`) | `200` | `400`, `401`, `413`, `422`, `429` | Supports offset and cursor traversal. Envelope now includes `next_cursor`/`prev_cursor` in addition to offset fields for backward compatibility. |
| POST | `/api/v1/orders` | Yes (`write`) | `201` | `400`, `401`, `403`, `409`, `413`, `422`, `429` | Order create validates non-empty/valid items, emits immutable mutation audit events, and supports idempotent replay with `Idempotency-Key`. |
| GET | `/api/v1/orders/{order_id}` | Yes (`read`) | `200` | `401`, `404`, `413`, `429` | Returns one order object and an `ETag` response header derived from order version metadata. |
| PATCH | `/api/v1/orders/{order_id}` | Yes (`write`) | `200` | `400`, `401`, `403`, `404`, `412`, `413`, `428`, `429` | Requires `If-Match` with current ETag and enforces lifecycle transitions (`PENDING->PAID->SHIPPED`, cancellation from `PENDING/PAID` only with reason). `Idempotency-Key` is not required for this route. |
| POST | `/api/v1/inventory/movements` | Yes (`write`) | `201` | `400`, `401`, `403`, `409`, `413`, `422`, `429` | Rejects `delta_qty=0`, emits immutable mutation audit events, and supports idempotent replay with `Idempotency-Key`. |

| GET | `/api/v1/inventory/levels` | Yes (`read`) | `200` | `401`, `413`, `429` | Offset pagination (`limit`, `offset`) and filters (`product_id`, `min_quantity`); returns `{results, limit, offset, total_count, next, prev}`. |
| GET | `/api/v1/analytics/daily-revenue` | Yes (`read`) | `200` | `401`, `403`, `413`, `422`, `429` | Business analytics API. Offset pagination (`limit`, `offset`) over bounded date-range query (`from`, `to`); returns `{results, limit, offset, total_count, next, prev}`. Tenant policy: internal/system/admin only (cross-customer aggregate). |
| GET | `/api/v1/analytics/cohort-retention` | Yes (`read`) | `200` | `400`, `401`, `403`, `413`, `429` | Business analytics API. **Active endpoint** with no deprecation window currently in effect. Offset pagination (`limit`, `offset`) for `cohort_month` (strict `YYYY-MM` only). Response rows include `{cohort_month, activity_month, active_customers, orders_placed, revenue, retention_rate}` inside the standard paginated envelope. Tenant policy: internal/system/admin only (cross-customer aggregate). |
| GET | `/api/v1/analytics/inventory-risk` | Yes (`read`) | `200` | `401`, `403`, `413`, `422`, `429` | Business analytics API. Offset pagination (`limit`, `offset`) over `as_of` (date); returns `{results, limit, offset, total_count, next, prev}`. Tenant policy: internal/system/admin only (cross-customer aggregate). |
| GET | `/api/v1/pipeline/runs` | Yes (`read`) | `200` | `401`, `413`, `422`, `429` | Pagination response includes `results`, `limit`, `offset`, `total_count`, `next`, `prev`. |

Authentication notes:
- OpenAPI schema stability: `components.securitySchemes` always publishes both `ApiKeyAuth` and `BearerAuth` so generated clients are contract-stable across environments.
- Runtime-enabled auth modes are explicit per operation via `x-auth-modes` (`["api_key"]` when bearer is disabled, `["api_key", "bearer"]` when enabled).
- Bearer-disabled invariant: when `AUTH_BEARER_ENABLED=false`, requests with `Authorization: Bearer <token>` are rejected with `401` (`bearer_disabled`) and are never reinterpreted as API keys.
- OpenAPI operations publish this invariant via `x-auth-invariant` so generated docs make the runtime behavior explicit.
- `/health` and `/ready` remain unauthenticated in runtime behavior and schema (`security: []`, `x-auth-modes: []`).

## 2) AuthZ matrix

| Endpoint | Required scope | Missing/invalid key | Valid key, insufficient scope |
| --- | --- | --- | --- |
| `GET /api/v1/protected/ping` | `read` | `401` | N/A |
| `GET /api/v1/orders` | `read` | `401` | N/A |
| `POST /api/v1/orders` | `write` | `401` | `403` |
| `GET /api/v1/orders/{order_id}` | `read` | `401` | N/A |
| `POST /api/v1/inventory/movements` | `write` | `401` | `403` |
| `GET /api/v1/inventory/levels` | `read` | `401` | N/A |
| `GET /api/v1/analytics/daily-revenue` | `read` | `401` | N/A |
| `GET /api/v1/analytics/cohort-retention` | `read` | `401` | N/A |
| `GET /api/v1/analytics/inventory-risk` | `read` | `401` | N/A |
| `GET /api/v1/pipeline/runs` | `read` | `401` | N/A |

## Runtime process baseline (container image defaults)

- Default image command launches `uvicorn app.runtime.main:app` with hardened process settings so image consumers do not need a command override for safe baseline behavior.
- Default environment-backed values:
  - `API_WORKER_COUNT=2`
  - `API_GRACEFUL_TIMEOUT_SECONDS=30`
  - `API_KEEPALIVE_TIMEOUT_SECONDS=5`
  - `API_MAX_REQUESTS=2000`
- Override guidance:
  - Override these environment variables to tune process behavior without replacing the full command.
  - Override `command` only when you need additional runtime flags/wrappers not covered by those variables.
  - Local development reload should be an explicit opt-in (`API_DEV_RELOAD=true` in local compose), and must not be used as a production default.

## 3) Operational invariants (non-negotiable)

1. **Request ID propagation**
   - Every API response includes `X-Request-ID`.
   - API error payloads include `request_id` and `timestamp`.
   - Request completion logs include request ID.

2. **Readiness semantics**
   - `/health` is liveness-only (process up/down) and never implies dependency readiness.
   - `/ready` is the dependency gate used for traffic routing decisions.
   - `/ready` returns `200` only when startup state is `READY` and required dependencies are healthy.
   - `/ready` returns `503` when startup state is `INIT`, `WARMING`, `FAILED`, or `SHUTTING_DOWN`, or when any required dependency is unhealthy.
   - `/ready` uses in-process caching with TTL from `READINESS_CACHE_TTL_SECONDS`.
   - `X-Readiness-Cache: miss` means the response was produced by a fresh readiness evaluation.
   - `X-Readiness-Cache: hit` means the response came from the readiness cache.
   - `X-Readiness-Checked-At` and `X-Readiness-Expires-At` expose the cached result generation/expiry timestamps.
   - Downstream checks use timeout `READINESS_DOWNSTREAM_TIMEOUT_SECONDS`.
   - `503` responses include `Retry-After` (bounded integer seconds) for probe backoff.
   - Responses continue to include platform correlation header `X-Request-ID`.

### `/ready` response contract (stable)

Field names below are contract-stable and type-stable for clients.

#### `200 OK`

Required fields:
- `status` (`string`) — readiness summary; value `ready`.
- `state` (`string`) — lifecycle state; value `READY`.
- `dependencies` (`object`) — dependency-keyed map (for example: `database`, `migrations`, `audit_sink`).
- `ready_at` (`string`, ISO-8601 UTC timestamp) — last transition time to ready.

Example:

```json
{
  "status": "ready",
  "state": "READY",
  "dependencies": {
    "database": {"status": "ok", "last_checked_at": "2026-03-31T12:00:00+00:00"},
    "migrations": {"status": "ok"},
    "audit_sink": {"status": "ok"}
  },
  "ready_at": "2026-03-31T12:00:00+00:00"
}
```

#### `503 Service Unavailable`

Required fields:
- `status` (`string`) — readiness summary; value `unhealthy`.
- `state` (`string`) — startup/lifecycle state: `INIT|WARMING|FAILED|SHUTTING_DOWN`.
- `dependencies` (`object`) — dependency-keyed map with per-dependency status.
- `last_error` (`string|null`) — latest known startup/dependency error summary.
- `retry_after_seconds` (`integer`) — bounded retry hint; mirrors `Retry-After`.
- `updated_at` (`string`, ISO-8601 UTC timestamp) — timestamp of last state update.

Example:

```json
{
  "status": "unhealthy",
  "state": "WARMING",
  "dependencies": {
    "database": {"status": "pending"},
    "migrations": {"status": "pending"},
    "audit_sink": {"status": "pending"}
  },
  "last_error": null,
  "retry_after_seconds": 5,
  "updated_at": "2026-03-31T11:59:57+00:00"
}
```

Dependency details:
- Dependency keys are stable, lowercase snake_case names.
- Per-dependency `status` values are: `pending`, `ok`, `failed`.
- Optional per-dependency fields:
  - `last_checked_at` (`string`, ISO-8601 UTC timestamp)
  - `error` (`string`)

### Startup state vocabulary and legal transitions

States:
- `INIT`: process started but startup checks not begun.
- `WARMING`: startup checks in progress; dependency gate closed.
- `READY`: startup complete; dependency gate open when dependencies remain healthy.
- `FAILED`: startup checks failed; dependency gate closed pending remediation/restart.
- `SHUTTING_DOWN`: termination sequence in progress; dependency gate closed.

Legal transitions:
- `INIT -> WARMING`
- `WARMING -> READY`
- `WARMING -> FAILED`
- `READY -> FAILED` (runtime dependency failure)
- `READY -> SHUTTING_DOWN`
- `FAILED -> WARMING` (restart/retry path)
- `FAILED -> SHUTTING_DOWN`
- `SHUTTING_DOWN -> INIT` (new process instance)

3. **Distributed rate-limit backend in reusable non-local deployments**
   - `ENV` values `dev`, `staging`, and `production` must run with `RATE_LIMIT_BACKEND=redis` (in-memory backend is local-only).
   - When `RATE_LIMIT_BACKEND=redis`, `RATE_LIMIT_REDIS_DSN` is required and `/ready` includes a `rate_limit_redis` component.
   - If `READINESS_ALLOW_RATE_LIMIT_REDIS_DEGRADED=false` (default), Redis rate-limit probe failures return `/ready` as `503`; setting it to `true` reports `degraded` while keeping overall readiness based on other required dependencies.

4. **Retry/timeout defaults**
   - Database helper defaults (`PostgresDatabase`):
     - `max_retries=3`
     - `retry_backoff_seconds=0.1`
     - `circuit_breaker_threshold=5`
     - `circuit_breaker_reset_seconds=30`
     - `healthcheck_cache_ttl_seconds=5`
   - API startup migration timeout default: `MIGRATION_TIMEOUT_SECONDS=60`.


### Migration notes

- `GET /api/v1/inventory/levels` now returns a paginated envelope instead of a top-level array. Clients must read `results[]` for inventory rows and use `next`/`prev` offsets for traversal.
- When request payload hardening is enabled (`REQUEST_SIZE_LIMIT_ENABLED=true`), API routes can return `413 payload_too_large` with the standard error envelope and `X-Request-ID`.


## 5) Canonical validation error envelope

All request validation failures (including malformed JSON and nested field errors) return:

```json
{
  "detail": {
    "code": "validation_error",
    "message": "Request validation failed.",
    "errors": [
      {"loc": ["body", "items", 0, "quantity"], "msg": "field required", "type": "value_error.missing"}
    ]
  },
  "request_id": "<uuid>",
  "timestamp": "2026-02-18T12:00:00+00:00"
}
```

All non-2xx responses include `detail.code`, `detail.message`, `request_id`, `timestamp`, and `X-Request-ID`.

## 6) Tenant enforcement notes

- Customer-bound endpoints (orders) enforce membership against `AuthContext.allowed_customer_ids`.
- Cross-customer aggregate endpoints (`/api/v1/inventory/levels`, `/api/v1/analytics/*`) are scoped as internal-only business analytics surfaces; external principals are denied in strict tenant mode.
- Privileged principals (`internal`, `system`, `admin`) remain explicitly allowed and are security-audit coded for allow/deny decisions.


### Order mutation examples

- PATCH transition:
  `PATCH /api/v1/orders/123` with `If-Match: "<etag>"` body `{"status":"PAID"}`.
- Cancellation:
  `PATCH /api/v1/orders/123` body `{"status":"CANCELLED","cancellation_reason":"Customer request"}`.
- Concurrency failure returns `412 precondition_failed`.
- Missing `If-Match` returns `428 precondition_required`.

Backward compatibility: offset pagination fields (`limit`, `offset`, `next`, `prev`, `total_count`) remain unchanged; cursor fields are additive.

Deprecation governance note: if deprecation is planned later, apply full deprecation policy (OpenAPI deprecated flag, runtime headers, sunset/docs URL, and transition window).
