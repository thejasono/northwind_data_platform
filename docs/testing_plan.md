# Local/Dev Testing Plan

## Recommended local/dev test plan (staged, easiest to debug)

This document covers the local/dev testing workflow only. It assumes `.env.local`, `make preflight-local`, and the local compose stack rooted at `docker-compose.yaml`. For production or staging validation, use [`docs/production_testing_plan.md`](./production_testing_plan.md).

The authoritative one-shot local validation command is:

```bash
make testing_plan_run_all
```

`run all` now means a fixed local workflow with this default stage order:

1. `baseline`
2. `seed`
3. `simulate-day` for the selected UTC run date
4. `historical-backfill-reset` for that same bounded UTC date window
5. `historical-backfill` for that same UTC date window
6. downstream `dbt-run` and `dbt-test` inside the historical-backfill flow
7. `dbt-range-local-prep` (seed + replay + range-window validation)
8. `dbt-range-local` (`dbt-run` then `dbt-test` in range mode, sequentially)
9. `observability`
10. `ordered-tests`
11. `failure-drills`

`firewall` and `single-run-bootstrap` are excluded from the default local path. They remain manual-only stages for targeted debugging.

Date/window defaults are deterministic unless you override them through `TESTING_PLAN_ARGS`:

- `--run-date` defaults to the current UTC date.
- `simulate-day` defaults to that same UTC date.
- `historical-backfill-reset` defaults to `START_DATE=END_DATE=<run-date>`.
- `historical-backfill` defaults to that same one-day UTC window.

The destructive reset is intentionally part of the canonical local path, but its scope is one UTC day only. Before reset begins, the wrapper logs the selected `run_date`, `simulate-day` date, and replay/reset window to both the main log and artifact files such as `run_context.txt` and `historical_backfill_reset_context.txt`. Stage-state artifacts continue to be written under `<artifact-dir>/stage-status/`.

Resume/debug controls still exist for targeted reruns and do not change the meaning of the default command: `--from-stage`, `--to-stage`, and repeatable `--skip-stage <name>`. Canonical stage names are `baseline`, `seed`, `simulate-day`, `historical-backfill-reset`, `historical-backfill`, `dbt-range-local-prep`, `dbt-range-local`, `observability`, `ordered-tests`, and `failure-drills`. Manual-only stage names are `firewall` and `single-run-bootstrap`.

Resume example after an observability failure:

```bash
make testing_plan_run_all TESTING_PLAN_ARGS="--from-stage observability --artifact-dir testing-plan-artifacts/resume-01"
```

Prechecks for the canonical path run automatically: observability validates Python availability for Prometheus-response checks, ordered-tests validates `pytest`, and failure-drills validates that the drill script is executable. `firewall` still requires `sudo`, `python3`, `iptables`, and `ss` when explicitly requested.
Local wrapper execution now requires a repo-local `.venv`; bootstrap it with `make venv-bootstrap` before running `make testing_plan_run_all` or `make ordered-test-execution`.

Environment/tooling contract for this plan:
- The wrapper hard-requires a host `docker` CLI with `docker compose` available on `PATH`; it fails immediately with `required command not found: docker` when that dependency is missing.
- The wrapper also hard-requires host `curl`, `make`, `tee`, and `python`.

Environment-file contract for this plan:
- `make preflight-local` sources `ENV_FILE` when provided and otherwise defaults to `.env.local`; the wrapper forwards its `--env-file` value into both Compose and `make preflight-local`.
- `make preflight-production` sources `.env.prod` and validates production requirements.
- `.env.local` is local-only; `.env.prod` is deployment-only. Do not commit non-example secret values.

### 3.1 Baseline validation (core runtime)
Start only base services:

```bash
docker compose --env-file .env.local -f docker-compose.yaml up --build -d --wait
docker compose --env-file .env.local -f docker-compose.yaml ps
```
What to confirm:

- `db` healthy
- `init` exited successfully
- `api` running

If not healthy, inspect logs:

```bash
docker compose --env-file .env.local -f docker-compose.yaml logs init api db redis --tail=200
```
Production/deploy entrypoints are intentionally out of scope for this document. For that workflow, use [`docs/production_testing_plan.md`](./production_testing_plan.md).


### 3.2 API runtime checks
Run API checks separately so failures are isolated from tooling/dbt issues.

```bash
API_BASE_URL=${API_BASE_URL:-http://localhost:8000}
API_KEY=${API_KEY:-local-dev-api-key}

curl --fail --silent --show-error --output /tmp/health.body --write-out '%{http_code}\n' "${API_BASE_URL}/health"
curl --fail --silent --show-error --output /tmp/ready.body --write-out '%{http_code}\n' "${API_BASE_URL}/ready"
curl --fail --silent --show-error -H "X-API-Key: ${API_KEY}" --output /tmp/protected_ping.body --write-out '%{http_code}\n' "${API_BASE_URL}/api/v1/protected/ping"
```

Expected results:

- `/health` returns `200`; the wrapper treats any non-2xx or transport failure as fatal.
- `/ready` returns `200`; the wrapper stores the response body and HTTP code artifact before failing.
- protected ping succeeds with a valid API key; failures are also artifact-backed instead of being lost in a pipe.
- the wrapper no longer overrides `READINESS_DOWNSTREAM_ENDPOINTS`; baseline readiness now uses the value resolved by Compose/env wiring (for example from `.env.local`) so it does not force a self-referential probe target

Readiness wiring note:
- By default, local compose leaves `READINESS_DOWNSTREAM_ENDPOINTS` empty, so `/ready` validates the core dependencies without forcing a host/LAN callback.
- Failure drills that intentionally force an unreachable downstream target must still use an explicit `READINESS_DOWNSTREAM_ENDPOINTS=...` override.

### 3.3 Tooling validation (dbt + scheduler)
Set reusable compose commands once per shell to avoid repeating long `docker compose` tuples:

```bash
TOOLING_COMPOSE="docker compose --env-file .env.local -f docker-compose.yaml -f docker-compose.tools.yaml -f docker-compose.tools.dev.yaml --profile dev"
```

#### 1) Start tooling stack
```bash
$TOOLING_COMPOSE up --build -d
$TOOLING_COMPOSE ps
```

#### 2) Canonical reseed
The fixed local wrapper always runs `make seed` after baseline startup. That reseed is no longer optional in `make testing_plan_run_all`.

```bash
make seed
```

#### 3) Canonical one-day activity generation
The fixed local wrapper always runs `make simulate-day RUN_DATE=<current-utc-date>` unless you override `--run-date` or `--simulate-day`.

```bash
make simulate-day RUN_DATE=$(date -u +%F)
```

#### 4) Canonical bounded reset + replay + downstream dbt
The fixed local wrapper always performs a one-day destructive reset first, then replays the same UTC day with `make nightly-backfill`, and finally runs `make dbt-run` plus `make dbt-test`.

#### 5) Historical backfill replay (ingestion-only command)
Use the raw commands below when you need to reproduce the canonical replay manually or widen the replay window beyond the default single UTC day.

No override (natural watermark advancement):

```bash
make nightly-backfill START_DATE=2026-03-10 END_DATE=2026-03-12
```

Optional forced replay window:

```bash
make nightly-backfill \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-12 \
  WATERMARK_OVERRIDE_START=1990-01-01T00:00:00Z
```

After backfill completes, the canonical wrapper continues with:

```bash
make dbt-run
make dbt-test
```

Canonical local range-prep stage (always part of `make testing_plan_run_all`):
- ensures deterministic baseline (`make seed`) before range execution (important for resume-from-stage usage)
- replays the selected range window via `make nightly-backfill`
- fail-fast validates at least one `raw.pipeline_runs` row with `status='SUCCESS'` exists inside `[START_DATE, END_DATE]`
- then runs range dbt commands sequentially (`dbt-run` then `dbt-test`)

If preconditions are missing, the run fails with:

```text
[dbt-range-local-prep][error] no SUCCESS raw.pipeline_runs rows found in [<start>, <end>]. Run nightly backfill for this window before range dbt.
```

Range dbt mode (inclusive business-event date window):
- `DBT_RANGE_START_DATE` / `DBT_RANGE_END_DATE` are inclusive business date boundaries.
- Staging selection in range mode is event-time based, not `raw.pipeline_runs.run_date` based.
- Orders use `coalesce(order_ts, created_at)`; other entities use `created_at` where present.
- Late-ingested records are included when their event timestamp is in-window, and in-window ingested records are excluded when their event timestamp is out-of-window.

```bash
DBT_RUN_SELECTION_MODE=range \
DBT_RANGE_START_DATE=2026-03-10 \
DBT_RANGE_END_DATE=2026-03-12 \
make dbt-run

DBT_RUN_SELECTION_MODE=range \
DBT_RANGE_START_DATE=2026-03-10 \
DBT_RANGE_END_DATE=2026-03-12 \
make dbt-test
```

#### 6) Iterative dbt-only loop (when raw relations already exist)
Use this for normal model iteration after bootstrap/backfill has already succeeded.

```bash
make dbt-run
make dbt-test
```

#### 6a) Destructive backfill-reset for all nightly raw partitions
This destructive reset is part of the canonical local wrapper, but the default scope is bounded to one UTC day only: `START_DATE=END_DATE=<run-date>`. Use the direct command below when you need the reset step by itself or need a different bounded range.

Deletes are keyed only by raw `run_date` partitions for all configured nightly raw tables.
The workflow prints the exact `DELETE FROM raw.<table> WHERE run_date BETWEEN ...` predicates before execution,
optionally rewinds matching `raw.pipeline_state`, and then stops. `make nightly-backfill` remains unchanged and should be run afterward to refill the window.

Without pipeline-state reset:

```bash
make nightly-backfill-reset \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-12
```

With pipeline-state reset for the matching nightly source tables:

```bash
make nightly-backfill-reset \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-10 \
  RESET_PIPELINE_STATE=true
```

Then replay and run dbt separately:

```bash
make nightly-backfill \
  START_DATE=2026-03-10 \
  END_DATE=2026-03-10
make dbt-run
make dbt-test
```

#### 7) Optional one-time backfill/rewind (single run)
Prefer one-shot env prefixing over editing `.env` so overrides cannot leak into later runs.
`RUN_DATE` and watermark overrides are different controls:
- `RUN_DATE` chooses the logical run partition/date for this execution.
- `WATERMARK_OVERRIDE_START` rewinds/sets incremental extraction start in `raw.pipeline_state`.
- `WATERMARK_OVERRIDE_TABLES` must be a comma-separated subset of configured source tables only:
  - `app.customers`
  - `app.products`
  - `app.orders`
  - `app.order_items`
  - `app.inventory_movements`
- Future-date rule: `WATERMARK_OVERRIDE_START` must be <= current UTC time unless `ALLOW_FUTURE_WATERMARK_OVERRIDE=true` (or `--allow-future-watermark-override`).

```bash
RUN_DATE=2024-02-01 \
WATERMARK_OVERRIDE_START=2024-02-01T00:00:00Z \
WATERMARK_OVERRIDE_TABLES=app.orders,app.order_items \
ALLOW_FUTURE_WATERMARK_OVERRIDE=false \
make dbt-bootstrap
```
Then continue normal flow without overrides:

```bash
make dbt-run
make dbt-test
```

#### 8) Full reset only (destructive)
```bash
make down
```

Troubleshooting dbt tooling stack/profile drift:

```bash
$TOOLING_COMPOSE ps
```

Use the same compose tuple (`docker-compose.yaml` + `docker-compose.tools.yaml` + `docker-compose.tools.dev.yaml --profile dev`) for every dbt-related command in the same session; mixing compose tuples can target a different container/env set.

Validate scheduler process is alive, running ingestion-only mode (`--skip-dbt`), and has executed its loop at least once:

```bash
$TOOLING_COMPOSE logs scheduler --tail=200
```

Run API ingress diagnostics in [API ingress diagnostics (production)](#34-api-ingress-diagnostics-production).

### 3.4 API ingress diagnostics (production)

This section documents the production ingress check that local operators may run as part of a deployment rehearsal. The full production/staging validation sequence lives in [`docs/production_testing_plan.md`](./production_testing_plan.md).

#### Firewall preflight + apply

```bash
set -a
source .env.local
set +a

scripts/security/apply_firewall_policy.sh print
sudo -E env FIREWALL_SCOPE=api-only scripts/security/apply_firewall_policy.sh apply
```

Rollback:

```bash
sudo scripts/security/apply_firewall_policy.sh rollback
```

Repeatability/idempotency check:

```bash
sudo -E env FIREWALL_SCOPE=api-only scripts/security/apply_firewall_policy.sh apply
sudo iptables -S DOCKER-USER | grep -c 'northwind-fw jump'
sudo iptables -S NORTHWIND-FW | grep 'northwind-fw'
```

Expected: exactly one `northwind-fw jump` in `DOCKER-USER`, and one coherent `NORTHWIND-FW` managed block (no duplicate repeated rules).

#### API ingress checks by topology

This section assumes the current shell already imported the ingress variables during the firewall preflight above. Example import sequence:

```bash
set -a
source .env.local
set +a
```

If you have not already sourced `.env.local`, use that earlier setup path before running the verification examples here. The commands below rely on the existing shell environment and therefore omit repeated `export API_*` lines.

Required environment variables before running `scripts/network/verify_api_ingress_policy.sh`:
- Required by default: `API_ALLOWED_CIDRS`, `API_LAN_HOST`
- Required for protected-route verification: `API_PROTECTED_PATH`, plus `API_INGRESS_TEST_KEY` or `API_KEY`
- Optional for allowed-only fallback when no disallowed local interface IP exists: `API_REQUIRE_DISALLOWED_SOURCE=false`

Topology detection and behavior follow the script's actual checks:
- `same-host` when `API_LAN_HOST` is assigned to a local interface on the machine running the script
- `remote-target` when `API_LAN_HOST` is not assigned locally
- The same command can therefore behave differently depending on which machine runs it
- The script prints whether host, topology mode, protected path, API key, allowed source, and disallowed source came from CLI flags, environment variables, auto-detection, or fallback behavior

Source-binding constraints:
- Any explicit `--allowed-source` or `--disallowed-source` must already be assigned to a local interface on the machine running the script
- Allowed sources must be inside `API_ALLOWED_CIDRS`
- Disallowed sources must be outside `API_ALLOWED_CIDRS`
- CLI flags override environment variables when both are provided

Operational clarification for `remote-target`: authoritative remote-target verification depends on a genuinely separate routed path. A disallowed local IP on the same host is not equivalent to an external blocked client path.

This verifier checks local listener presence plus allowed/disallowed API ingress behavior for the tested routes. It does not prove full application correctness beyond those route-level ingress assertions.

Same-host example:

```bash
scripts/network/verify_api_ingress_policy.sh
```

Expected behavior: the script prints `Topology mode: same-host`, verifies local listener presence plus allowed `/health` and any configured protected-path request, and prints `Disallowed source binding: <skipped> [same-host mode: local disallowed-source check not meaningful]` by default.

Remote-target example:

```bash
scripts/network/verify_api_ingress_policy.sh
```

Expected behavior: the script prints `Topology mode: remote-target`, verifies the allowed source succeeds, and requires the disallowed source to return `403` or a blocked/no-response result.

Forced same-host diagnostic example:

```bash
scripts/network/verify_api_ingress_policy.sh \
  --host 10.230.56.12 \
  --allowed-source <local-interface-ip-inside-10.230.56.0/24> \
  --disallowed-source <local-interface-ip-outside-10.230.56.0/24> \
  --force-local-disallowed-check \
  --api-protected-path /api/v1/protected/ping \
  --api-key <valid-api-key>
```

Expected behavior: the script warns that same-host disallowed probes are diagnostic only and non-authoritative. If the forced local disallowed check returns `HTTP 200`, treat that as an inconclusive topology artifact rather than ordinary blocked-ingress evidence.

Pass criteria:

- Same-host mode: local listener detected; allowed source returns `2xx/3xx` for `/health`; protected-path checks succeed when configured; skipped disallowed checks do not count as failures.
- Remote-target mode: allowed source returns `2xx/3xx`; disallowed source is blocked or returns `403`.
- Diagnostic same-host mode: an `HTTP 200` warning is not authoritative firewall-policy failure evidence.
- Results should remain deterministic across repeated runs after firewall re-apply.

Common failure interpretations:

- `could not auto-select allowed source`: no local interface IP matched `API_ALLOWED_CIDRS`.
- `could not auto-select disallowed source`: no extra local interface IP exists outside `API_ALLOWED_CIDRS`; use `API_REQUIRE_DISALLOWED_SOURCE=false` or `--single-source`.
- `no local listener detected on tcp/8000`: API is not listening on the expected host port.
- allowed probe not returning `2xx/3xx`: API unhealthy, misrouted, or protected-path/API-key mismatch.

### 3.5 Acceptance checklist

- Firewall policy preflight and `FIREWALL_SCOPE=api-only` apply complete successfully.
- Repeated `apply_firewall_policy.sh apply` leaves a single managed jump and coherent managed rule block.
- Allowed/disallowed API tests pass from distinct source contexts.
- Rollback removes managed rules and re-apply reproduces the same managed block.
- Production ingress acceptance is API-only and does not depend on pgAdmin checks.

What “tooling works” means:

- `make dbt-bootstrap` (nightly extract/load + dbt run/test) succeeds
- no `dbt deps` step is required because this repo intentionally has no `packages.yml` or external dbt packages
- `dbt run` materializes models when rerun manually
- `dbt test` passes when rerun manually
- scheduler logs show `scripts.pipeline.run_nightly` execution with `--skip-dbt` (ingestion-only; no in-container dbt CLI calls)
- scheduler logs do **not** contain `dbt CLI is not available in PATH`
- API readiness/ingress checks meet required pass criteria

### 3.6 Observability validation (Prometheus + OTEL collector + exporters)

This overlay uses the preferred pattern: the API sends OTLP HTTP metrics to `otel-collector:4318`, and the collector republishes them on a Prometheus scrape endpoint at `otel-collector:9464`. Prometheus still scrapes the infrastructure exporters directly. Do not point the API at Prometheus unless you also change Prometheus configuration to enable OTLP ingest; that is not how this local stack is wired.

Bring up with the observability overlay:

```bash
OBSERVABILITY_COMPOSE="docker compose --env-file .env.local -f docker-compose.yaml -f docker-compose.observability.yaml -f docker-compose.tools.yaml -f docker-compose.tools.dev.yaml --profile dev"
$OBSERVABILITY_COMPOSE up --build -d
$OBSERVABILITY_COMPOSE ps
```

Sanity-check the top-level surfaces:

```bash
curl --fail --silent --show-error --output /tmp/prometheus-ready.body --write-out '%{http_code}\n' http://localhost:9090/-/ready
curl --silent --show-error http://localhost:9464/metrics > /tmp/otel-metrics.txt
head -n 20 /tmp/otel-metrics.txt
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=up'
```

Expected topology in this overlay:

- Prometheus scrape jobs: `prometheus`, `node_exporter`, `postgres_exporter`, `redis_exporter`, `statsd_exporter`, `otel_collector`
- OTLP ingest endpoint for the API: `http://otel-collector:4318/v1/metrics`
- Collector Prometheus export endpoint: `http://otel-collector:9464/metrics`
- Chosen observability model: `api` emits OTLP metrics to the collector; Prometheus does **not** scrape a separate `api` job for application metrics.

#### 3.6.1 Exporter scrape health

These checks validate only the exporter/scrape path. They do **not** prove API OTEL metrics are arriving.

Verify exporter reachability from Prometheus with copy-safe one-line queries:

```bash
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=up{job=~"prometheus|node_exporter|postgres_exporter|redis_exporter|statsd_exporter"}'
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=scrape_duration_seconds{job=~"prometheus|node_exporter|postgres_exporter|redis_exporter|statsd_exporter"}'
docker compose --env-file .env.local -f docker-compose.yaml -f docker-compose.observability.yaml logs prometheus --tail=200
```

Expected result shape: one series per exporter job above with value `"1"`.

#### 3.6.2 API OTEL metric ingestion health

These checks validate the separate OTLP path: `api -> otel-collector -> Prometheus scrape`.

First confirm the API container is configured to ship metrics to the collector OTLP endpoint. In this repo, `/v1/metrics` is the collector ingest URL, not an API route exposed by the FastAPI service:

```bash
docker compose --env-file .env.local -f docker-compose.yaml -f docker-compose.observability.yaml exec api /bin/sh -lc 'env | grep ^OTEL_EXPORTER_OTLP'
```

Then confirm Prometheus can scrape the collector through the canonical topology queries:

```bash
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=up{job="otel_collector"}'
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=scrape_duration_seconds{job="otel_collector"}'
```

Generate API traffic so the histogram has something to export. Run each command separately so the transcript stays copy-paste safe:

```bash
API_BASE_URL="${API_BASE_URL:-http://localhost:8000}"
API_KEY="${API_KEY:-local-dev-api-key}"

curl --fail --silent --show-error --output /tmp/health.body "${API_BASE_URL}/health"
curl --fail --silent --show-error --output /tmp/ready.body "${API_BASE_URL}/ready"
curl --fail --silent --show-error -H "X-API-Key: ${API_KEY}" --output /tmp/protected_ping.body "${API_BASE_URL}/api/v1/protected/ping"
sleep 20
```

`/health`, `/ready`, and `/api/v1/protected/ping` validate routing and auth behavior only. They do **not** validate that the OTEL -> collector -> Prometheus pipeline is working.

Concrete smoke checks proving API-emitted instruments reached the local stack:

```bash
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=http_server_duration_milliseconds_count{service_name="northwind-data-platform-api"}'
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=http_server_duration_milliseconds_sum{service_name="northwind-data-platform-api"}'
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=http_server_duration_milliseconds_bucket{service_name="northwind-data-platform-api"}'
```

Expected result shape: at least one returned series from the `http_server_duration_milliseconds_*` histogram family after the traffic above. Filter by `service_name="northwind-data-platform-api"` to isolate the API service in the current topology.

#### 3.6.3 Grafana dashboard smoke (metrics + traces)

This check validates Grafana itself, not just raw Prometheus/Tempo endpoints:
- Grafana API health and datasource provisioning (`prometheus`, `tempo`)
- Dashboard provisioning for `Trace Alerting Overview`
- Spanmetrics query via Grafana Prometheus datasource proxy
- Trace search via Grafana Tempo datasource proxy

Run the one-shot smoke target:

```bash
make grafana-dashboard-smoke
```

By default it uses:
- `GRAFANA_URL=http://localhost:3000`
- `GRAFANA_ADMIN_USER=admin`
- `GRAFANA_ADMIN_PASSWORD=admin`
- `PROMETHEUS_URL=http://localhost:9090`
- `API_BASE_URL=http://localhost:8000`

Override any of those as needed via env vars. The command writes artifacts under `testing-plan-artifacts/grafana-smoke-<timestamp>/`.
The target is fail-closed: if Prometheus/Grafana/Tempo are unreachable or query checks fail, the command exits non-zero.

Check generator/exporter logs and Prometheus rule loading:

```bash
docker compose --env-file .env.local -f docker-compose.yaml -f docker-compose.observability.yaml logs daily_activity_generator node_exporter prometheus --tail=200
curl -s http://localhost:9090/api/v1/rules
```

What to look for:

- Prometheus ready endpoint returns success
- Prometheus query checks should validate JSON `status=success`, not just save the response body.
- Avoid `curl | head` under `set -o pipefail`; save full responses, then derive any truncated preview from the saved artifact.
- `up` queries return targets with value `1` for expected exporter jobs and for `otel_collector`
- `http_server_duration_milliseconds_count`, `_sum`, or `_bucket` returns API-labeled series after traffic generation
- daily generator logs show successful run/write (no exceptions)
- Prometheus startup logs do not report missing rule files from `/etc/prometheus/rules`
- Prometheus rules API shows the expected rule groups loaded from `/etc/prometheus/rules`
- Prometheus logs show successful scraping (or no repeated exporter scrape failures)

### 3.7 Test execution order
Run tests in this order to isolate failures:

1. Unit/contract (fast, no heavy infra)
2. Integration (with db/redis)
3. Migration up/down check
4. Load tests last

```bash
make ordered-test-execution
```

The wrapper lives at `scripts/ops/run_ordered_tests.sh`. Its integration stage now delegates to `make test-targeted-integration`, which brings up local `db`/`redis`, wires `TEST_DATABASE_URL`/`DATABASE_URL` internally, and runs the canonical targeted integration pytest groups. It keeps each stage in an explicit block with `set -euo pipefail`, prints `stage complete` markers after successful stages, and pipes the full run through `tee` without masking non-zero exits.

### 3.8 Failure drills (minimum set)
Run at least one outage drill and one downstream-timeout drill:

```bash
./scripts/ops/run_failure_drills.sh --env-file .env.local --compose-file docker-compose.yaml
```

The script runs:
- baseline startup,
- DB outage and recovery,
- downstream-timeout failure,

and captures:
- `docker compose ps`,
- `docker compose logs --timestamps api db redis init`,
- `/ready` response headers and bodies,
- summary artifacts for first unhealthy and recovery observations.

Readiness cache headers:
- `X-Readiness-Cache: miss` = fresh readiness evaluation
- `X-Readiness-Cache: hit` = cached readiness response
- `X-Readiness-Checked-At` = cached result creation time
- `X-Readiness-Expires-At` = cached result expiry time

Interpretation:
- Docker health for `api` reflects `/health` liveness only.
- `/ready` reflects traffic readiness and can return `503` while the container still appears `healthy`.

Pass criteria:
- Baseline startup: `/ready` returns `200` with database + downstream components healthy
- DB drill: readiness degrades while DB is unavailable, then recovers after DB returns
- Downstream-timeout drill: readiness returns `503` under forced timeout condition
- `api` can remain `healthy` during the downstream-timeout drill because the Docker healthcheck uses `/health`, not `/ready`

For debugging only, you can set `READINESS_CACHE_TTL_SECONDS=0` to remove readiness cache delay from local timing observations.
