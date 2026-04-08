# Production Validation Plan

## Scope

This document covers the single production validation path for staging/production runtime verification. Use it for deployment-oriented checks that depend on `.env.prod`, `make preflight-production`, and `docker-compose.prod.yaml`.

Do not use [`docs/testing_plan.md`](./testing_plan.md) as evidence of production behavior. That document is the local/dev testing plan for `.env.local`, `make preflight-local`, and `docker-compose.yaml`.

## Production runtime contract

Production validation is the ordered runtime pipeline below, not an API-only startup check:

1. preflight
2. database ready
3. migrate
4. ingest
5. dbt run
6. dbt smoke (`tag:prod_smoke` only)
7. dbt-range-prod-prep (production-seed + explicit range ingests + range-window validation)
8. dbt-range-run
9. dbt-range-smoke (`tag:prod_smoke` only, range mode)
10. transformed-data API smoke
11. ingress/TLS/proxy verification
12. observability verification
13. trace observability smoke
14. Grafana observability smoke (required; fail-closed)
15. alert-delivery spike verification
16. artifact capture

`migrate`, `ingest`, `dbt run`, and `dbt smoke` are explicit one-shot jobs. They are not implied by API startup. Firewall checks, failure drills, and destructive reset are excluded from the default production run. Artifact capture remains part of the default workflow.

## Entry points

Host tooling contract: the production wrapper is not containerized; it hard-requires host `docker`, `docker compose`, `curl`, `make`, `tee`, `python3`, `openssl`, and `jq` on `PATH`, and it fails immediately during wrapper startup when any of them are missing.

The authoritative one-shot production validation command is:

```bash
make testing_plan_run_all_production
```

`run all` means the fixed production workflow above. Standard behavior does not require extra arguments. Optional overrides still pass through `TESTING_PLAN_PRODUCTION_ARGS`, for example:

```bash
make testing_plan_run_all_production \
  TESTING_PLAN_PRODUCTION_ARGS="--run-date 2026-03-20 --artifact-dir testing-plan-artifacts-production/manual-20260320"
```

Direct stage entry points:

```bash
make production-db-ready
make production-migrate PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1
make production-seed PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1
make production-ingest PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1
make production-dbt-run PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1
make production-dbt-smoke PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1
make production-observability-state PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1

# Optional dbt range mode (inclusive business-event date window)
make production-dbt-run PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1 DBT_RUN_SELECTION_MODE=range DBT_RANGE_START_DATE=2026-03-18 DBT_RANGE_END_DATE=2026-03-20
make production-dbt-smoke PROD_RUN_DATE=2026-03-20 PROD_RUN_ID=prod-core-2026-03-20-1 DBT_RUN_SELECTION_MODE=range DBT_RANGE_START_DATE=2026-03-18 DBT_RANGE_END_DATE=2026-03-20
```

`make production-seed` mirrors the production wrapper seed bootstrap behavior: it ensures production-mode services are ready, restores `/app/northwind.sql` only when base source tables are missing, reapplies migrations when required, and runs `scripts.pipeline.seed_app --force`.

## One-shot production jobs in compose

`docker-compose.prod.yaml` now defines the authoritative production jobs:

- `migrate`: `alembic upgrade head`
- `ingest`: `python -m scripts.pipeline.run_nightly --skip-dbt --allow-rerun`
- `dbt_run`: `dbt run`
- `dbt_smoke`: `dbt test --select tag:prod_smoke`
- `observability_state`: writes durable textfile metrics for the orchestrated run into the shared node-exporter collector volume

The wrapper exports `RUN_ID` and `RUN_DATE` into those jobs and forwards `DBT_RUN_SELECTION_MODE` plus optional `DBT_RANGE_START_DATE`/`DBT_RANGE_END_DATE` when set. After range stages run, both transformed-data API smoke and production observability verification validate against the range anchor identity (`range_anchor_run_id` / `range_anchor_run_date`) so latest-run assertions match the deterministic range context. The `dbt_run` job now persists `dbt_status=SUCCESS|FAILED` back into `raw.pipeline_runs`, so downstream API and observability checks validate durable pipeline state instead of inferring success from container exit status alone.

Range dbt semantics are event-time based in both local and production modes:
- `DBT_RANGE_START_DATE` / `DBT_RANGE_END_DATE` are inclusive business date boundaries.
- Analytics row selection in range mode is based on business timestamps from raw payloads, not selected `run_id`s from `raw.pipeline_runs`.
- Orders use `coalesce(order_ts, created_at)`; other entities use `created_at` where present.

For production range verification, the wrapper now enforces deterministic run identity:
- `dbt-range-prod-prep` seeds explicit ingest runs for the selected range dates using stable run IDs
- range dbt execution uses a stable anchor run identity (`range_anchor_run_id` / `range_anchor_run_date`) so `scripts.pipeline.run_dbt_job` can persist `dbt_status` back into exactly one `raw.pipeline_runs` row
- range dbt run/smoke execute sequentially (run first, smoke second)

Before range dbt commands run, the wrapper fail-fast validates that at least one successful `raw.pipeline_runs` row exists in the selected window. If missing, it fails with:

```text
[dbt-range-prod-prep][error] no SUCCESS raw.pipeline_runs rows found in [<start>, <end>]. Run production-ingest for this window before range dbt.
```

## Ingress, TLS, and Proxy Verification

The production stack uses a dedicated ingress proxy with TLS termination and mTLS client authentication.

### Local-host verification
The automated production wrapper (`make testing_plan_run_all_production`) performs automated TLS/mTLS verification from the local host to ensure the ingress path is healthy.

### External client/device verification
For connecting external devices (phones, tablets, second PCs) to the production API over the LAN, see the specialized guide:

- [External Device (LAN) Access — Production Mode](./domains/operations/external_device_access_production.md)

## `tag:prod_smoke` definition

The inline production dbt selector is intentionally bounded. It currently includes:

- critical `not_null` and `unique` checks on core dimensions/facts and the two serving aggregates
- a small number of high-value `relationships` checks (`fact_orders.customer_id`, `agg_inventory_risk.product_id`)
- a latest-transform assertion ensuring `agg_inventory_risk` and `agg_daily_revenue` are at least as fresh as the latest successful pipeline run

It intentionally excludes broader or expensive checks such as full-history scans and large fact-table relationship sweeps.

Run it directly with:

```bash
docker compose --env-file .env.prod -f docker-compose.prod.yaml run --rm --no-deps dbt_smoke
```

## Authoritative transformed-data API smoke

The authoritative smoke target is:

```text
GET /api/v1/analytics/inventory-risk?as_of=<latest-successful-run-date>
```

The wrapper first queries:

```text
GET /api/v1/pipeline/runs?limit=5&offset=0&sort=run_ts
```

It then asserts:

- pipeline-runs endpoint returns `200`
- latest run matches the orchestrated `RUN_ID` and `RUN_DATE`
- latest run status is `SUCCESS`
- latest run `dbt_status` is `SUCCESS`
- inventory-risk endpoint returns `200`
- response body is structurally valid JSON with transformed fields (`product_id`, `as_of`, `risk_score`, `running_balance`)
- `as_of` equals the latest successful pipeline run date
- at least one transformed row is returned

## Ingress / TLS / proxy verification

Ingress verification runs only after migrate, ingest, dbt run, dbt smoke, and transformed-data API smoke have succeeded.

The wrapper validates the production ingress path from `docker-compose.prod.yaml` by capturing:

- `/health` headers and body
- `/ready` headers and body
- protected endpoint headers/body through ingress
- a TLS handshake transcript from `openssl s_client`

These artifacts are stored in the production artifact directory and provide handshake/header evidence rather than internal-container-only health output.

## Observability verification

The wrapper verifies more than readiness-only state:

- Prometheus `/-/ready`
- Alertmanager `/-/ready`
- Prometheus target visibility for `prometheus`, `alertmanager`, `node_exporter`, `postgres_exporter`, and `redis_exporter`
- Prometheus target visibility for `otel_collector` (required for trace + spanmetrics path)
- durable pipeline-state metrics in Prometheus for the orchestrated `RUN_ID`/`RUN_DATE`:
  - `northwind_pipeline_ingest_last_success`
  - `northwind_pipeline_dbt_last_success`
- Alertmanager receiver/config visibility via the status API

The durable pipeline-state metrics are produced by `scripts/ops/write_pipeline_observability_metrics.py`, which writes textfile metrics derived from `raw.pipeline_runs` into the shared node-exporter collector directory.

### Grafana dashboard smoke

After trace observability smoke, the wrapper attempts a Grafana dashboard smoke at `GRAFANA_BASE_URL`:

- verifies Grafana API health/auth
- verifies provisioned datasources (`prometheus`, `tempo`)
- verifies the `Trace Alerting Overview` dashboard is discoverable
- executes spanmetrics query through Grafana Prometheus datasource proxy
- executes trace search through Grafana Tempo datasource proxy

This stage is fail-closed: unreachable Grafana, auth failure, missing dashboard, or datasource query failures fail the production run.

## Alert-delivery spike verification

After baseline observability checks pass, the wrapper runs an explicit alert-delivery spike to prove the notification path is active:

- captures a Prometheus baseline query for `sum by (receiver) (alertmanager_notifications_total{job="alertmanager"})`
- injects a controlled synthetic alert into Alertmanager via `scripts/ops/verify_alert_pipeline.sh`
- verifies expected Alertmanager receiver routing (`EXPECTED_ALERTMANAGER_RECEIVERS`)
- polls Prometheus and asserts notification counters increment for each expected receiver

This stage is part of `make testing_plan_run_all_production` by default and is skipped only when `--skip-observability` is set.

## Artifact layout

Default output directory:

```text
testing-plan-artifacts-production/<utc-timestamp>/
```

Expected files include:

- `preflight_output.txt`
- `compose_ps.txt`
- `compose_logs.txt`
- `migrate_output.txt`
- `alembic_current.txt`
- `ingest_output.txt`
- `dbt_run_output.txt`
- `dbt_smoke_output.txt`
- `api_transformed_smoke.txt`
- `health_headers.txt`
- `ready_headers.txt`
- `protected_ping_headers.txt`
- `protected_ping.json`
- `tls_handshake.txt`
- `observability_verification.txt`
- `observability/` query and readiness artifacts
- `grafana_dashboard_smoke.txt` (when Grafana smoke runs)
- `grafana_dashboard_smoke.txt`
- `grafana-smoke/grafana_dashboard_smoke_summary.json`
- `alertmanager/verify_alert_pipeline.log`
- `alertmanager/verify_alert_pipeline_report.json`
- `alert-delivery/prometheus_alertmanager_notifications_before.json`
- `alert-delivery/prometheus_alertmanager_notifications_after.json`
- `alert-delivery/alert_delivery_spike_report.json`

## Local/dev cross-link

For workstation testing, container debugging, dbt iteration, or `.env.local` compose runs, use [`docs/testing_plan.md`](./testing_plan.md) instead.

## Slack + Alertmanager visible proof (end-to-end)

For each production run, use the generated artifacts plus Slack evidence as the acceptance record:

- confirm `alertmanager/verify_alert_pipeline_report.json` has `status: passed` and a non-empty `smoke_id`
- confirm `alert-delivery/alert_delivery_spike_report.json` has `status: passed` and positive receiver deltas
- confirm the Slack channel configured by `ALERTMANAGER_SLACK_CHANNEL` contains the smoke notifications for `MetricsAlertPipelineSmoke` and `TraceAlertPipelineSmoke` during the same run window
