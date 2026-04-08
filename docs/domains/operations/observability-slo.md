# Observability metrics and alert semantics

## SLOs for observability metrics
- Latency: `http.server.duration` P95 < 300ms on protected read routes.
- Capacity latency budget: `http.server.duration` P99 < 400ms for sustained capacity headroom.
- Error rate: 5xx < 1% per 5m on protected routes.
- Auth failures: `auth_failures_total` rate anomaly alert when > 3x 7-day baseline.
- Idempotency anomalies: security audit `idempotency_conflict` and `idempotency_replay` spikes > threshold.
- Readiness degradation: `readiness_failures_total` > 0 for 3 consecutive windows.

## Metric units
- `http.server.duration` is recorded with OpenTelemetry unit `ms` and exported to Prometheus as the `http_server_duration_milliseconds_*` histogram family.
- Alert latency thresholds in `prometheus/rules/api_slo_alerts.yml` are therefore expressed in milliseconds.

## Export model and Prometheus label mapping
- Supported model chosen for this repository: **API OTLP metrics -> OTEL collector -> Prometheus scrape**.
- The API does **not** expose a native Prometheus `api` scrape target in `prometheus.yml`; Prometheus scrapes only the collector job `otel_collector` for API application metrics.
- `app/observability/metrics.py` sets the OTEL resource attribute `service.name=<service name>` on the meter provider.
- `otel-collector-config.yaml` enables `resource_to_telemetry_conversion`, so resource attributes are copied into Prometheus labels during export.
- As a result, `service.name` is expected to appear in Prometheus as the normalized label `service_name`, for example `service_name="backend-data-platform-api"`.
- API SLO alerts must therefore scope application-metric queries with `job="otel_collector"` and `service_name="backend-data-platform-api"` so they do not aggregate unrelated collector-exported services.
- Availability for the API metric path is defined as presence of the collector-exported `target_info{job="otel_collector",service_name="backend-data-platform-api"}` series, not `up{job="api"}`.

## Alert semantics
- Warning: threshold breached for one window.
- Critical: threshold breached for 3 consecutive windows or hard outage signal.


## Ownership-label policy for alert rules
- Model decision: ownership labels are statically enforced in-repo (not rendered from deployment environment).
- Every alert in `prometheus/rules/api_slo_alerts.yml` must carry explicit `team` and `service` labels with production ownership values.
- Template placeholders are prohibited, including generic defaults (`api`, `service`, `changeme`, `replace-me`) and template-pattern service names (`template-*` / `template_*`).
- CI release-gate check: `python scripts/ci/check_observability_ownership_labels.py`.

## Performance evidence artifact schema (required)
Performance thresholds are enforced only from structured JSON artifacts (manual summaries are rejected). Required top-level provenance fields:
- `commit_sha` (must match CI commit under validation)
- `generated_at` / `generated_at_epoch_seconds` (must satisfy freshness window)
- `environment`
- `profile_set`
- `source`
- `tool`
- `tool_version`
- `scenario_metadata` with entries for `load`, `stress`, and `soak`
- `profiles[]` with aggregate and per-route metrics

## Minimum route and sample coverage policy
- `scripts/ci/check_performance_thresholds.py` validates route coverage against protected API routes from the runtime/OpenAPI contract.
- Every route listed in `required_route_coverage` must be present in artifact `route_metrics`; missing coverage fails CI even if latency/error thresholds pass.
- Every protected route not excluded by policy must have a threshold budget entry in `critical_routes`.
- Aggregate and route-level minimum sample sizes must pass `min_samples_per_profile`, route `min_samples`, and `min_samples_for_percentiles` thresholds.


## Metrics exporter startup behavior baseline

- `METRICS_EXPORTER=otlp` now enforces environment-aware startup behavior:
  - `ENV=local`: OTLP metric exporter initialization failures log a warning and fall back to console metric export so local startup remains non-blocking.
  - non-local environments (`dev`, `staging`, `production`, etc.): OTLP metric exporter initialization failures are treated as startup failures and emit lifecycle event metric `app_lifecycle_events_total{stage="startup",status="metrics_otlp_init_failed"}` before raising.
- Non-local deployments must set a valid OTLP metrics endpoint (directly via `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` or inherited tracer endpoint) when OTLP export is enabled.

## SMB go-live minimum baseline
- Availability SLO: API up/serving for >= 99.9% monthly.
- Latency SLO: P95 < 300ms, P99 < 400ms.
- Error-rate SLO: 5xx < 1% over rolling 5m windows.

## Required alert routes and ownership mapping
- API down / sustained 5xx / latency breach alerts must route to SMB-operable destinations:
  - Slack: `ALERTMANAGER_SLACK_WEBHOOK_URL` + `ALERTMANAGER_SLACK_CHANNEL`.
  - Optional on-call escalation relay (webhook/email/incident platform) managed by Ops.
- Ownership labels: `team=platform-observability`, `service=backend-data-platform-api`.

- DR drill failures are currently enforced via scheduled CI drill + evidence gate; a Prometheus DR drill alert is deferred until a first-class `dr_restore_drill_status` metric is emitted and scraped.
- Use this document and current CI gate outputs as the source of truth for DR metric export and alert semantics.

## Alert smoke test procedure
1. Trigger synthetic alert from `scripts/ops/verify_alert_pipeline.sh`.
2. Confirm Slack destination receipt in < 5 minutes.
3. Acknowledge and resolve alert.
4. Record owner + timestamp in go-live evidence bundle.


## Terminology guardrails
- Business analytics API routes use `/api/v1/analytics/*` and are not Prometheus scrape targets.
- Observability metrics include Prometheus `/metrics` endpoints on exporters, OTLP `/v1/metrics`, and telemetry instruments/counters such as `http.server.duration`, `auth_failures_total`, `readiness_failures_total`, `dependency_failures_total`, and `app_lifecycle_events_total`.
- Operational probes are limited to `/health` and `/ready`.
