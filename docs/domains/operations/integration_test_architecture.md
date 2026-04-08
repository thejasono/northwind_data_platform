# Integration-oriented test architecture

## Current source of truth

The integration-oriented test surface is aligned to the current code boundaries, not the historical `tests/api/test_api_integration.py` grouping.

### Layer contract

- **API contract tests (`tests/api/` with stubbed stores)** cover route policy, schema envelopes, pagination metadata, OpenAPI/auth invariants, and versioning/deprecation policy semantics. They anchor to `app/routes/`, `app/routes/schemas/`, and `app/contracts/`.
- **API integration tests (`tests/api/*_integration.py`)** cover cross-component flows that must exercise the route layer plus a live Postgres-backed `PostgresDatabase` facade. They anchor to `app/routes/` plus `app/db/`.
- **DB-focused tests (`tests/db/`)** cover repository behavior, transaction boundaries, retry/circuit-breaker behavior, and facade-compatibility guarantees. They anchor to `app/db/`.
- **Runtime tests (`tests/runtime/`)** cover pipeline orchestration, watermark management, dbt execution gates, and API exposure of runtime telemetry. They anchor to `schema/`, `app/runtime/`, and `app/lifecycle/`.

## Fixture model and external services

### Fixtures

- `migrated_db`: Postgres reachable and schema migrated only.
- `seeded_app_db`: `migrated_db` plus sample application data from `scripts.pipeline.seed_app`.
- `warehouse_prepared_db`: `seeded_app_db` plus `dbt deps/run/test` and analytics warehouse state.
- `client`: lightweight FastAPI client backed by the dummy store from `app_factory`; no Postgres or dbt work.
- `seeded_client`: live API client against `seeded_app_db`.
- `warehouse_client`: live API client against `warehouse_prepared_db`.

### Required services by test category

| Category | Required services |
| --- | --- |
| Contract-only API tests | Python only |
| API integration for orders/inventory | Postgres + migrated schema + seeded app data |
| Warehouse consistency checks | Postgres + seeded app data + dbt CLI/materialized analytics schema |
| Runtime pipeline orchestration | Postgres; dbt CLI only for the explicit dbt gate test |
| Redis-backed rate-limit tests | Redis only for `tests/network/` integration paths |

## End-to-end behaviors that remain required

- Order create/get/list flows, including DB persistence and inventory-adjacent write flows.
- Order listing sort semantics, cursor pagination, and invalid cursor/offset combinations.
- Optimistic concurrency for order patch via `If-Match`.
- Order cancellation rule requiring `cancellation_reason`.
- Order creation transaction rollback on item insert failure.
- Inventory movement writes and inventory-level reads.
- Warehouse-backed analytics consistency for daily revenue and inventory risk.
- Nightly pipeline watermark advancement, idempotent reruns, dbt failure recording, and dbt CLI gate behavior.
- DB facade/repository retry, circuit-breaker, and compatibility behavior that callers still rely on.

## Behaviors intentionally not recreated as heavyweight integration tests

- Cohort retention warehouse equality is **not** kept as a heavyweight parity assertion. `GET /api/v1/analytics/cohort-retention` remains an active analytics endpoint, and no deprecation window is currently in effect.
- Pure schema defaulting and validation semantics stay in contract/unit tests such as `tests/db/test_schema_defaults.py` and `tests/api/test_api_validation.py`.
- OpenAPI route policy, pagination envelope, and auth metadata stay in `tests/api/test_api_contract_runtime.py` and related contract suites.

## Legacy inventory and replacement matrix

| Legacy test | Verified behavior | Classification | Dependencies | Behavior still exists | Replacement decision |
| --- | --- | --- | --- | --- | --- |
| `test_orders_crud_and_inventory` | Order create/get/list plus inventory movement and inventory-level visibility | API CRUD + inventory side effect | Postgres, seeded sample data, live API app | Yes | Replaced by `tests/api/test_orders_api_integration.py::test_orders_crud_and_inventory_side_effects` |
| `test_order_creation_rolls_back_on_item_failure` | Order create transaction rolls back on FK/item failure | API CRUD | Postgres, seeded sample data | Yes | Kept as API integration in `tests/api/test_orders_api_integration.py` |
| `test_orders_list_supports_sorting_and_cursors` | Order sorting plus multi-page traversal | Sorting/cursor pagination | Postgres, seeded sample data | Yes | Kept and modernized in `tests/api/test_orders_api_integration.py` |
| `test_orders_list_allows_updated_at_sort` | `updated_at` sort ordering | Sorting/cursor pagination | Postgres, seeded sample data | Yes | Folded into `test_orders_list_supports_sorting_and_cursor_navigation` |
| `test_metrics_endpoints_match_warehouse` | API analytics parity with warehouse tables for revenue, cohorts, inventory risk | Metrics/warehouse consistency | Postgres, seeded data, dbt, warehouse state | Partially; cohort endpoint remains active and is contract-covered | Replaced by warehouse parity test for daily revenue + inventory risk, with cohort coverage reduced to contract compatibility only |
| `test_order_patch_requires_if_match_and_enforces_transition` | `If-Match`, valid state transition, stale ETag rejection | Optimistic concurrency via `If-Match` | Postgres, seeded sample data | Yes | Kept and modernized in `tests/api/test_orders_api_integration.py` |
| `test_order_cancel_requires_reason` | Cancellation requires explicit reason | Order cancellation | Postgres, seeded sample data | Yes | Kept and modernized in `tests/api/test_orders_api_integration.py` |
| `test_orders_cursor_pagination_and_invalid_combination` | Cursor traversal and offset+cursor rejection | Sorting/cursor pagination | Postgres, seeded sample data | Yes | Folded into `test_orders_list_supports_sorting_and_cursor_navigation` |
| `test_pipeline_updates_watermarks_and_is_idempotent` | Watermarks advance and reruns skip | Pipeline runtime behavior | Postgres | Yes | Kept in `tests/runtime/test_nightly_pipeline_runtime_integration.py` |
| `test_pipeline_records_dbt_failures` | Failed dbt run recorded in pipeline metadata | Pipeline runtime behavior | Postgres | Yes | Kept in `tests/runtime/test_nightly_pipeline_runtime_integration.py` |
| `test_pipeline_runs_dbt_gate` | Real dbt CLI gate succeeds | Pipeline runtime behavior | Postgres, dbt CLI | Yes | Kept in `tests/runtime/test_nightly_pipeline_runtime_integration.py` |
| `test_pk_hash_avoids_delimiter_collisions` | PK hash stability for composite keys | Pipeline runtime behavior | Python only | Yes | Kept in runtime test module |
| `test_local_dbt_runner_vars_include_raw_schema` | dbt vars payload includes raw schema | Pipeline runtime behavior | Python only | Yes | Kept in runtime test module |
| `test_default_retry_and_circuit_settings` | Default DB core tunables | DB helper behavior | Postgres | Yes | Moved to `tests/db/test_database_facade_compatibility.py` |
| `test_custom_retry_and_circuit_settings` | Custom DB core tunables | DB helper behavior | Postgres | Yes | Moved to `tests/db/test_database_facade_compatibility.py` |
| `test_create_order_validates_status` | Repository rejects invalid status | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_create_order_rolls_back_on_item_failure` | Repository transaction rollback | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_list_orders_filters_and_orders_results` | Repository filtering, sorting, offset paging | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_list_orders_is_deterministic_with_same_timestamp` | Stable tie-break ordering by `order_id` | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_add_inventory_movement_requires_non_zero_delta` | Inventory delta cannot be zero | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_retries_on_transient_errors` | Retry wrapper handles transient errors | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_create_order_does_not_use_retry_wrapper` | Create-order path bypasses generic retry wrapper | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_healthcheck_circuit_breaker_and_cache` | Circuit breaker opens and resets | DB helper behavior | Postgres, seeded sample data | Yes | Moved to `tests/db/test_orders_repository_integration.py` |
| `test_core_lifecycle_methods_delegate_via_getattr` | Facade delegates lifecycle methods to `DatabaseCore` | DB helper behavior | Postgres | Yes | Moved to `tests/db/test_database_facade_compatibility.py` |
| `test_core_passthrough_wrappers_removed_but_compatibility_preserved` | Explicit wrappers removed while compatibility remains | DB helper behavior | Postgres | Yes | Moved to `tests/db/test_database_facade_compatibility.py` |

## Deprecation governance note

If deprecation is planned later, apply full deprecation policy (OpenAPI deprecated flag, runtime headers, sunset/docs URL, and transition window).

## Retired legacy files

- `tests/api/test_api_integration.py`: retired because it mixed API CRUD, warehouse parity, and pagination concerns into one heavyweight module.
- `tests/runtime/test_pipeline_runtime.py`: retired in favor of a runtime-named module that maps directly to nightly pipeline behavior.
- `tests/db/test_database_helpers.py`: retired because it mixed repository behavior, core tunables, and compatibility shims in one file.
