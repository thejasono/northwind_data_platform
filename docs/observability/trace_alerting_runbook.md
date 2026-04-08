# Trace alerting runbook

## Architecture flow

1. API exports OTLP spans/metrics to `otel-collector:4318`.
2. Collector traces pipeline applies `memory_limiter`, probabilistic sampling, and batching.
3. Collector exports sampled traces to Tempo (`otlp/tempo` -> `tempo:4317`).
4. Collector `spanmetrics` connector converts server spans into Prometheus metrics.
5. Collector metrics pipeline exports both app metrics and span-derived metrics on `:9464`.
6. Prometheus scrapes collector/exporters, evaluates `prometheus/rules/trace_slo_alerts.yml`, and sends alerts to Alertmanager (`alertmanager:9093`).
7. Alertmanager routes to Slack using env-driven webhook config.
8. Grafana reads Prometheus + Tempo datasources for SLO panels and trace drilldown.

## Required environment variables

- `ALERTMANAGER_SLACK_WEBHOOK_URL`: Slack incoming webhook URL for alerts.
- `ALERTMANAGER_SLACK_CHANNEL`: Slack channel for receiver output.
- `ALERTMANAGER_RUNBOOK_URL`: URL shown in alerts for operator runbook references.
- `GRAFANA_ADMIN_USER`: local Grafana admin username.
- `GRAFANA_ADMIN_PASSWORD`: local Grafana admin password.

Notes:
- Slack webhook is intentionally env-driven; no secret is hardcoded in compose or Alertmanager YAML.
- Missing webhook does not stop stack startup but alert delivery will fail.

## PII guardrails for tracing attributes

Allowed span attributes (high cardinality controls still apply):
- `service.name`
- `span.name`
- `status.code`
- `span.kind`
- `http.method`
- `http.route`
- `http.status_code`
- `net.peer.name`
- `db.system`

Blocked attributes (must not be added manually):
- `http.request.body`
- `http.response.body`
- `http.request.header.authorization`
- `http.request.header.cookie`
- `enduser.id`
- `user.email`
- `customer.email`
- `customer.phone`
- `payment.card_number`
- `payment.cvv`
- any API keys, bearer tokens, DSNs, passwords, or raw SQL bind values.

Current code guardrail summary:
- `app/observability/tracing.py` uses FastAPI and psycopg2 auto-instrumentation only; no custom request payload/user secret attributes are attached by this repository code.
- Keep it that way unless a reviewed allowlist is added.

## Trigger a test alert

1. Start stack with observability overlay:
   - `docker compose --env-file .env.local -f docker-compose.yaml -f docker-compose.observability.yaml up -d`
2. Generate baseline traffic:
   - `for i in $(seq 1 120); do curl -s -o /dev/null -H "X-API-Key: ${API_KEY:-local-dev-api-key}" http://localhost:8000/api/v1/protected/ping; done`
3. Generate error traffic (404s) to force elevated error ratio:
   - `for i in $(seq 1 180); do curl -s -o /dev/null -H "X-API-Key: ${API_KEY:-local-dev-api-key}" http://localhost:8000/api/v1/protected/ping/does-not-exist; done`
4. Wait for rule `TraceHighErrorRatioByOperation` to pass `for` duration and verify:
   - `curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=ALERTS{alertname="TraceHighErrorRatioByOperation"}' | jq .`

## Pivot path: alert -> metric -> trace

1. In Alertmanager/Slack, capture labels: `service_name`, `span_name`, `http_route`.
2. In Prometheus, query the matching spanmetrics series for the same label set:
   - `traces_spanmetrics_calls_total`
   - `traces_spanmetrics_duration_bucket`
3. In Grafana dashboard "Trace Alerting Overview", filter to affected route/operation.
4. Use dashboard "Explore traces in Tempo" link; set query to affected service and route.
5. In Tempo, inspect a representative trace, then inspect child spans (DB calls, downstream calls).

## Known failure modes

- Collector down:
  - Symptoms: no fresh `traces_spanmetrics_*` metrics; no new traces in Tempo.
  - Check: `docker compose ... ps otel-collector`, collector logs.
- Tempo down:
  - Symptoms: metrics still present, trace lookups fail in Grafana Explore.
  - Check: `docker compose ... ps tempo`, `curl http://localhost:3200/ready`.
- Slack webhook missing/invalid:
  - Symptoms: alerts fire in Prometheus/Alertmanager but no Slack message.
  - Check Alertmanager logs for receiver/post errors; verify `ALERTMANAGER_SLACK_WEBHOOK_URL`.
- Prometheus rule not loaded:
  - Symptoms: expected trace alerts never evaluate/firing.
  - Check: `curl -s http://localhost:9090/api/v1/rules | jq '.data.groups[] | select(.name=="trace-slo-alerts")'`.
