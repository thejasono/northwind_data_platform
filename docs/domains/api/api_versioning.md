# API Versioning Policy

## Scope and intent
This project publishes a versioned **public API contract** and keeps infrastructure-specific endpoints separate. The goal is to avoid ambiguity between:

- application routes that clients should call, and
- OpenTelemetry collector/exporter endpoints such as `/v1/metrics`, which are **not** API version prefixes for this service.

## Canonical public base path
- **Canonical base path:** `/api/v1`
- All public business endpoints (orders, inventory, business analytics APIs, pipeline views, auth test endpoint) are documented under `/api/v1/*` in OpenAPI. The business analytics API uses `/api/v1/analytics/*`.
- Operational probes remain unversioned:
  - `/health` (liveness probe)
  - `/ready` (readiness probe)

Observability metrics stay separate from the business API namespace:
  - Prometheus scrape endpoints such as `/metrics` on exporters
  - OTLP collector URLs such as `/v1/metrics`

## Legacy alias removal status
Root-level public business endpoint aliases are no longer served. Paths such as `/orders`, `/metrics/*`, `/pipeline/*`, and `/protected/ping` now return `404 Not Found`.

Clients must call the versioned contract under `/api/v1/*`.

## Backward compatibility commitment for v1
Within `v1`:

1. Existing paths and response fields are not removed without a deprecation period.
2. Additive changes are preferred (new optional fields, new optional query params, new endpoints).
3. Behavioral changes that could affect clients must be announced with migration notes and test coverage.

## Deprecation procedure
When a route/field needs to be retired in `v1`:

1. Add route metadata in `app/contracts/deprecations.py` with docs URL and optional sunset date.
2. Mark operation as deprecated in route definition (`deprecated=True`) so OpenAPI surfaces it.
3. Emit runtime headers for deprecated calls:
   - `Deprecation: true`
   - optional `Sunset: <HTTP-date>`
   - `Link: <...>; rel="deprecation"`
4. Keep operation active for at least one deprecation window before removal.

### Example

- When a future route is deprecated, apply the full procedure above so both OpenAPI and runtime headers expose the migration window.

## Rules for future `/api/v2`
Introduce `/api/v2` only when a clean compatibility path in `v1` is not feasible.

Before release:

1. Keep `/api/v1` live in parallel for the stated migration window.
2. Publish a route-by-route migration table (`v1` → `v2`).
3. Provide explicit examples of changed payload shapes and semantics.
4. Make CI validate both version prefixes while overlap exists.


## Current v1 compatibility note

- `GET /api/v1/inventory/levels` moved from array payload to offset pagination envelope (`results`, `limit`, `offset`, `total_count`, `next`, `prev`) while staying within v1; this is treated as a contract evolution requiring migration notes and runtime contract tests.
- `413 payload_too_large` may be returned by protected API routes when request-size hardening is enabled.
