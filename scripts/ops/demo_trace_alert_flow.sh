#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

COMPOSE_CMD=${COMPOSE_CMD:-"docker compose --env-file .env.local -f docker-compose.yaml -f docker-compose.observability.yaml"}
API_BASE_URL=${API_BASE_URL:-"http://localhost:8000"}
PROM_URL=${PROM_URL:-"http://localhost:9090"}
ALERTMANAGER_URL=${ALERTMANAGER_URL:-"http://localhost:9093"}
API_KEY=${API_KEY:-"local-dev-api-key"}

info() {
  printf '\n[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

query_prom() {
  local query=$1
  curl -sG "${PROM_URL}/api/v1/query" --data-urlencode "query=${query}"
}

info "Ensuring observability services are up (otel-collector, prometheus, alertmanager, grafana, tempo)."
# shellcheck disable=SC2086
${COMPOSE_CMD} up -d otel-collector prometheus alertmanager grafana tempo api

info "Generating baseline successful traffic."
for _ in $(seq 1 80); do
  curl -s -o /dev/null -H "X-API-Key: ${API_KEY}" "${API_BASE_URL}/api/v1/protected/ping" || true
done

info "Generating synthetic error traffic to breach trace error ratio threshold."
for _ in $(seq 1 220); do
  curl -s -o /dev/null -H "X-API-Key: ${API_KEY}" "${API_BASE_URL}/api/v1/protected/ping/does-not-exist" || true
done

info "Waiting for Prometheus to evaluate trace alert rules (up to 12 minutes)."
for _ in $(seq 1 72); do
  resp=$(query_prom 'ALERTS{alertname="TraceHighErrorRatioByOperation",alertstate="firing"}')
  if echo "$resp" | jq -e '.status=="success" and (.data.result | length) > 0' >/dev/null; then
    info "TraceHighErrorRatioByOperation is firing."
    echo "$resp" | jq .
    break
  fi
  sleep 10
done

info "Current trace-alert states from Prometheus."
query_prom 'ALERTS{alertname=~"Trace.*"}' | jq .

info "Alertmanager receiver status."
curl -s "${ALERTMANAGER_URL}/api/v2/status" | jq '.config.original'

cat <<'EOF'

Next operator actions:
1. Open Grafana: http://localhost:3000 (dashboard: Trace Alerting Overview).
2. Confirm request-rate/error-ratio/p95 panels align with alert labels.
3. Use the dashboard's "Explore traces in Tempo" link.
4. In Tempo Explore, filter by service.name=backend-data-platform-api and affected route/span.
EOF
