#!/usr/bin/env bash
set -euo pipefail
set -E

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

usage() {
  cat <<'USAGE'
Usage: ./scripts/ops/run_testing_plan_production.sh [options]

Runs the ordered production-core verification flow:
preflight -> db ready -> migrate -> ingest -> dbt run -> dbt smoke ->
dbt-range-prod-prep -> dbt-range-run -> dbt-range-smoke ->
API transformed-data smoke -> ingress/TLS/proxy verification ->
observability verification -> trace observability smoke -> grafana observability smoke ->
alert-delivery spike verification ->
artifact capture.

Host requirements: docker, docker compose, curl, make, tee, python3, openssl, and jq must be installed and available on PATH.

Options:
  --env-file PATH               Env file for compose interpolation (default: .env.prod)
  --run-date YYYY-MM-DD         Pipeline run_date to execute (default: current UTC date)
  --run-id VALUE                Pipeline run_id override (default: prod-core-<run-date>-<epoch>)
  --api-base-url URL            Production-facing ingress URL override
  --api-key VALUE               API key override for protected/API smoke checks
  --skip-startup                Advanced override: skip compose startup and only run the ordered jobs/checks
  --skip-observability          Advanced override: skip observability verification/smoke stages
  --skip-cleanup                Advanced override: leave production compose resources running after completion
  --artifact-dir DIR            Artifact directory (default: testing-plan-artifacts-production/<utc-ts>)
  -h, --help                    Show this help text
USAGE
}

step_log() {
  log_info "$@"
}

run() {
  step_log "CMD: $(redact_command_text "$*")"
  "$@"
}

redact_command_text() {
  local text="$1"
  text="$(printf '%s' "$text" | sed -E \
    -e 's/(--api-key[[:space:]]+)[^[:space:]]+/\1[REDACTED]/g' \
    -e 's/(X-API-Key:[[:space:]]*)[^"[:space:]]+/\1[REDACTED]/g' \
    -e 's/(PRODUCTION_API_KEY=)[^[:space:]]+/\1[REDACTED]/g' \
    -e 's/(API_KEYS=)[^[:space:]]+/\1[REDACTED]/g' \
    -e 's/(API_KEY_HASHES=)[^[:space:]]+/\1[REDACTED]/g' \
    -e 's/(DATABASE_URL=)[^[:space:]]+/\1[REDACTED]/g' \
    -e 's/(POSTGRES_PASSWORD=)[^[:space:]]+/\1[REDACTED]/g')"
  printf '%s\n' "$text"
}

is_truthy() {
  local value="${1:-}"
  case "${value,,}" in
    true|1|yes|on) return 0 ;;
    *) return 1 ;;
  esac
}

is_placeholder_value() {
  local value="${1:-}"
  local lowered="${value,,}"
  [[ -z "${value// }" ]] && return 0
  case "$lowered" in
    *replace_with*|*replace-with*|*placeholder*|ghcr.io/your-org/*|ghcr.io/example/*)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

ensure_csv_value() {
  local csv="${1:-}"
  local expected="$2"
  local item
  IFS=',' read -r -a items <<< "$csv"
  for item in "${items[@]}"; do
    if [[ "${item// /}" == "$expected" ]]; then
      printf '%s\n' "$csv"
      return 0
    fi
  done
  if [[ -n "${csv// }" ]]; then
    printf '%s,%s\n' "$csv" "$expected"
  else
    printf '%s\n' "$expected"
  fi
}

docker_image_exists() {
  local image_ref="$1"
  docker image inspect "$image_ref" >/dev/null 2>&1
}

build_local_fallback_images() {
  if [[ "$APP_IMAGE" == "$LOCAL_APP_IMAGE_DEFAULT" ]]; then
    if docker_image_exists "$APP_IMAGE"; then
      step_log "Reusing existing local production fallback app image: $APP_IMAGE"
    else
      step_log "Building local production fallback app image: $APP_IMAGE"
      run docker build --target runtime -t "$APP_IMAGE" .
    fi
  fi
  if [[ "$DBT_IMAGE" == "$LOCAL_DBT_IMAGE_DEFAULT" ]]; then
    if docker_image_exists "$DBT_IMAGE"; then
      step_log "Reusing existing local production fallback dbt image: $DBT_IMAGE"
    else
      step_log "Building local production fallback dbt image: $DBT_IMAGE"
      run docker build --target dbt-tools -t "$DBT_IMAGE" .
    fi
  fi
}

extract_first_plain_api_key() {
  local raw="${1:-}"
  [[ -n "${raw// }" ]] || return 0
  python3 - <<'PY' "$raw"
import json
import sys

raw = sys.argv[1].strip()
if not raw:
    raise SystemExit(0)

if raw.startswith("{"):
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        for key in payload:
            text = str(key).strip()
            if text:
                print(text)
                raise SystemExit(0)

first = raw.split(",", 1)[0].strip()
if ":" in first:
    first = first.split(":", 1)[0].strip()
if first:
    print(first)
PY
}

ensure_local_production_tls_material() {
  local tls_dir="secrets/tls"
  local ca_key="$tls_dir/ca.key"
  local ca_crt="$tls_dir/ca.crt"
  local server_key="$tls_dir/tls.key"
  local server_csr="$tls_dir/tls.csr"
  local server_crt="$tls_dir/tls.crt"
  local server_ext="$tls_dir/server.ext"
  local client_key="$tls_dir/client.key"
  local client_csr="$tls_dir/client.csr"
  local client_crt="$tls_dir/client.crt"
  local client_ext="$tls_dir/client.ext"
  local client_ca_crt="$tls_dir/client_ca.crt"

  mkdir -p "$tls_dir"

  if [[ ! -f "$ca_key" || ! -f "$ca_crt" ]]; then
    step_log "Generating local production testing CA in $tls_dir"
    run openssl req -x509 -nodes -newkey rsa:2048 \
      -keyout "$ca_key" \
      -out "$ca_crt" \
      -days 365 \
      -subj '/CN=northwind-production-testing-ca'
  fi

  if [[ ! -f "$server_key" || ! -f "$server_crt" ]]; then
    cat > "$server_ext" <<'EOF'
subjectAltName=DNS:localhost,IP:127.0.0.1
extendedKeyUsage=serverAuth
EOF
    run openssl req -nodes -newkey rsa:2048 \
      -keyout "$server_key" \
      -out "$server_csr" \
      -subj '/CN=127.0.0.1'
    run openssl x509 -req \
      -in "$server_csr" \
      -CA "$ca_crt" \
      -CAkey "$ca_key" \
      -CAcreateserial \
      -out "$server_crt" \
      -days 365 \
      -extfile "$server_ext"
  fi

  if [[ ! -f "$client_key" || ! -f "$client_crt" ]]; then
    cat > "$client_ext" <<'EOF'
extendedKeyUsage=clientAuth
EOF
    run openssl req -nodes -newkey rsa:2048 \
      -keyout "$client_key" \
      -out "$client_csr" \
      -subj '/CN=northwind-production-testing-client'
    run openssl x509 -req \
      -in "$client_csr" \
      -CA "$ca_crt" \
      -CAkey "$ca_key" \
      -CAcreateserial \
      -out "$client_crt" \
      -days 365 \
      -extfile "$client_ext"
  fi

  run cp "$ca_crt" "$client_ca_crt"
}

write_stage_status() {
  local stage="$1"
  local status="$2"
  local note="${3:-}"
  local path="$STAGE_STATUS_DIR/${stage}.status"
  {
    printf 'stage=%s\n' "$stage"
    printf 'status=%s\n' "$status"
    printf 'timestamp=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    if [[ -n "$note" ]]; then
      printf 'note=%s\n' "$note"
    fi
  } > "$path"
}

append_stage_summary() {
  local stage="$1"
  local action="$2"
  printf '%s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$stage" "$action" >> "$ARTIFACT_DIR/stage-summary.log"
}

execute_stage() {
  local stage="$1"
  local exit_code=0
  shift

  write_stage_status "$stage" running
  append_stage_summary "$stage" running
  step_log "Starting stage: $stage"
  set +e
  ( set -e; "$@" )
  exit_code=$?
  set -e

  if [[ "$exit_code" -eq 0 ]]; then
    write_stage_status "$stage" completed
    append_stage_summary "$stage" completed
    step_log "Completed stage: $stage"
    return 0
  fi

  write_stage_status "$stage" failed "exit_code=${exit_code}"
  append_stage_summary "$stage" failed
  step_log "Stage failed: $stage (exit=${exit_code})"
  return "$exit_code"
}

capture_final_compose_artifacts() {
  "${COMPOSE[@]}" ps > "$ARTIFACT_DIR/compose_ps_final.txt" || log_warn "compose ps final failed"
  "${COMPOSE[@]}" logs --timestamps --tail=400 "${CORE_SERVICES[@]}" > "$ARTIFACT_DIR/compose_logs_final.txt" || log_warn "compose logs final failed"
}

ENV_FILE=".env.prod"
RUN_DATE="$(date -u +%F)"
RUN_ID=""
DBT_RUN_SELECTION_MODE="${DBT_RUN_SELECTION_MODE:-single}"
DBT_RANGE_START_DATE="${DBT_RANGE_START_DATE:-}"
DBT_RANGE_END_DATE="${DBT_RANGE_END_DATE:-}"
RANGE_START_DATE=""
RANGE_END_DATE=""
RANGE_ANCHOR_RUN_DATE=""
RANGE_ANCHOR_RUN_ID=""
SKIP_STARTUP=false
SKIP_OBSERVABILITY=false
SKIP_CLEANUP=false
ARTIFACT_DIR="testing-plan-artifacts-production/$(date -u +%Y%m%dT%H%M%SZ)"
API_BASE_URL_OVERRIDE=""
API_KEY_OVERRIDE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      [[ $# -ge 2 ]] || usage_error "--env-file requires a value" usage
      ENV_FILE="$2"
      shift 2
      ;;
    --run-date)
      [[ $# -ge 2 ]] || usage_error "--run-date requires a value" usage
      RUN_DATE="$2"
      shift 2
      ;;
    --run-id)
      [[ $# -ge 2 ]] || usage_error "--run-id requires a value" usage
      RUN_ID="$2"
      shift 2
      ;;
    --api-base-url)
      [[ $# -ge 2 ]] || usage_error "--api-base-url requires a value" usage
      API_BASE_URL_OVERRIDE="$2"
      shift 2
      ;;
    --api-key)
      [[ $# -ge 2 ]] || usage_error "--api-key requires a value" usage
      API_KEY_OVERRIDE="$2"
      shift 2
      ;;
    --skip-startup)
      SKIP_STARTUP=true
      shift
      ;;
    --skip-observability)
      SKIP_OBSERVABILITY=true
      shift
      ;;
    --skip-cleanup)
      SKIP_CLEANUP=true
      shift
      ;;
    --artifact-dir)
      [[ $# -ge 2 ]] || usage_error "--artifact-dir requires a value" usage
      ARTIFACT_DIR="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage_error "Unknown argument: $1" usage
      ;;
  esac
done

[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE"
require_cmd docker
require_cmd curl
require_cmd make
require_cmd tee
require_cmd python3
require_cmd openssl
require_cmd jq

mkdir -p "$ARTIFACT_DIR"
STAGE_STATUS_DIR="$ARTIFACT_DIR/stage-status"
mkdir -p "$STAGE_STATUS_DIR"
LOG_FILE="$ARTIFACT_DIR/run_testing_plan_production.log"
exec > >(tee "$LOG_FILE") 2>&1

SOURCE_ENV_FILE="$ENV_FILE"
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

LOCAL_POSTGRES_PASSWORD_DEFAULT="northwind-prod-local-postgres-password-2026"
LOCAL_APP_IMAGE_DEFAULT="northwind_data_platform-api:latest"
LOCAL_DBT_IMAGE_DEFAULT="northwind_data_platform-dbt:latest"
LOCAL_PRODUCTION_API_KEY_DEFAULT="prod-testing-admin-key-2026"
LOCAL_PRODUCTION_API_BASE_URL_DEFAULT="https://127.0.0.1"
LOCAL_API_ROLE_SCOPES_DEFAULT="admin:read|write,read:read"

if is_placeholder_value "${POSTGRES_PASSWORD:-}"; then
  POSTGRES_PASSWORD="$LOCAL_POSTGRES_PASSWORD_DEFAULT"
fi

if is_placeholder_value "${APP_IMAGE:-}"; then
  step_log "APP_IMAGE in ${SOURCE_ENV_FILE} is a placeholder; using local fallback tag ${LOCAL_APP_IMAGE_DEFAULT}"
  APP_IMAGE="$LOCAL_APP_IMAGE_DEFAULT"
fi

if is_placeholder_value "${DBT_IMAGE:-}"; then
  step_log "DBT_IMAGE in ${SOURCE_ENV_FILE} is a placeholder; using local fallback tag ${LOCAL_DBT_IMAGE_DEFAULT}"
  DBT_IMAGE="$LOCAL_DBT_IMAGE_DEFAULT"
fi

PROJECT_DATABASE_NAME="${PROJECT_DATABASE_NAME:-northwind}"
POSTGRES_DB="${POSTGRES_DB:-$PROJECT_DATABASE_NAME}"
POSTGRES_USER="${POSTGRES_USER:-postgres}"
if is_placeholder_value "${DATABASE_URL:-}"; then
  DATABASE_URL="postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@db:5432/${PROJECT_DATABASE_NAME}"
fi

if [[ -z "${API_KEYS:-}" && -z "${API_KEY_HASHES:-}" && -z "${API_KEY_TABLE:-}" ]]; then
  API_KEYS="${LOCAL_PRODUCTION_API_KEY_DEFAULT}:admin"
  API_INGRESS_TEST_KEY="${API_INGRESS_TEST_KEY:-$LOCAL_PRODUCTION_API_KEY_DEFAULT}"
  API_KEY_SECRET_PATH=""
fi

if [[ "${API_KEYS:-}" == "${LOCAL_PRODUCTION_API_KEY_DEFAULT}:admin" || -z "${API_ROLE_SCOPES:-}" ]]; then
  API_ROLE_SCOPES="$LOCAL_API_ROLE_SCOPES_DEFAULT"
fi

if [[ -z "${OTEL_EXPORTER_OTLP_METRICS_ENDPOINT:-}" ]]; then
  METRICS_ENABLED=false
fi

TRUSTED_PROXY_SOURCES="$(ensure_csv_value "${TRUSTED_PROXY_SOURCES:-}" "172.16.0.0/12")"
API_ALLOWED_CIDRS="$(ensure_csv_value "${API_ALLOWED_CIDRS:-}" "127.0.0.1/32")"

RUN_ID="${RUN_ID:-prod-core-${RUN_DATE}-$(date -u +%s)}"
RANGE_START_DATE="${DBT_RANGE_START_DATE:-$RUN_DATE}"
RANGE_END_DATE="${DBT_RANGE_END_DATE:-$RUN_DATE}"
RANGE_ANCHOR_RUN_DATE="$RANGE_END_DATE"
RANGE_ANCHOR_RUN_ID="${RUN_ID}-range-${RANGE_ANCHOR_RUN_DATE}"
API_KEY_FROM_CONFIG="$(extract_first_plain_api_key "${API_KEYS:-}")"
PRODUCTION_API_BASE_URL="${API_BASE_URL_OVERRIDE:-${PRODUCTION_API_BASE_URL:-${API_BASE_URL:-$LOCAL_PRODUCTION_API_BASE_URL_DEFAULT}}}"
PRODUCTION_API_KEY="${API_KEY_OVERRIDE:-${PRODUCTION_API_KEY:-${API_KEY:-${API_INGRESS_TEST_KEY:-${API_KEY_FROM_CONFIG:-}}}}}"
PRODUCTION_TLS_CA_FILE="${PRODUCTION_TLS_CA_FILE:-${API_TLS_CA_FILE:-}}"
PRODUCTION_TLS_CERT_FILE="${PRODUCTION_TLS_CERT_FILE:-${API_TLS_CERT_FILE:-}}"
PRODUCTION_TLS_KEY_FILE="${PRODUCTION_TLS_KEY_FILE:-${API_TLS_KEY_FILE:-}}"
PROMETHEUS_BASE_URL="${PROMETHEUS_BASE_URL:-http://127.0.0.1:9090}"
ALERTMANAGER_BASE_URL="${ALERTMANAGER_BASE_URL:-http://127.0.0.1:9093}"
GRAFANA_BASE_URL="${GRAFANA_BASE_URL:-}"
GRAFANA_ADMIN_USER="${GRAFANA_ADMIN_USER:-}"
GRAFANA_ADMIN_PASSWORD="${GRAFANA_ADMIN_PASSWORD:-}"
EXPECTED_ALERTMANAGER_RECEIVERS="${EXPECTED_ALERTMANAGER_RECEIVERS:-sre-slack}"
API_HEALTH_PATH="${API_HEALTH_PATH:-/health}"
API_READY_PATH="${API_READY_PATH:-/ready}"

[[ -n "$PRODUCTION_API_BASE_URL" ]] || die "PRODUCTION_API_BASE_URL is required (or pass --api-base-url)"
[[ -n "$PRODUCTION_API_KEY" ]] || die "PRODUCTION_API_KEY is required (or pass --api-key)"
[[ -n "$GRAFANA_BASE_URL" ]] || die "GRAFANA_BASE_URL is required for production Grafana smoke"
[[ -n "$GRAFANA_ADMIN_USER" ]] || die "GRAFANA_ADMIN_USER is required for production Grafana smoke"
[[ -n "$GRAFANA_ADMIN_PASSWORD" ]] || die "GRAFANA_ADMIN_PASSWORD is required for production Grafana smoke"
[[ -n "${OTEL_EXPORTER_OTLP_ENDPOINT:-}" ]] || die "OTEL_EXPORTER_OTLP_ENDPOINT is required for production trace smoke"
[[ -n "${OTEL_EXPORTER_OTLP_METRICS_ENDPOINT:-}" ]] || die "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT is required for production metrics smoke"
python3 - <<'PY' "$RANGE_START_DATE" "$RANGE_END_DATE"
from datetime import date
import sys

start = date.fromisoformat(sys.argv[1])
end = date.fromisoformat(sys.argv[2])
if start > end:
    raise SystemExit("DBT range validation failed: start date must be <= end date.")
PY

if is_truthy "${INGRESS_MTLS_REQUIRED:-false}" || [[ -z "$PRODUCTION_TLS_CA_FILE" || -z "$PRODUCTION_TLS_CERT_FILE" || -z "$PRODUCTION_TLS_KEY_FILE" ]]; then
  ensure_local_production_tls_material
  PRODUCTION_TLS_CA_FILE="${PRODUCTION_TLS_CA_FILE:-./secrets/tls/ca.crt}"
  PRODUCTION_TLS_CERT_FILE="${PRODUCTION_TLS_CERT_FILE:-./secrets/tls/client.crt}"
  PRODUCTION_TLS_KEY_FILE="${PRODUCTION_TLS_KEY_FILE:-./secrets/tls/client.key}"
fi

build_local_fallback_images

RESOLVED_ENV_FILE="$(mktemp "${TMPDIR:-/tmp}/northwind-prod-env.XXXXXX")"
RUNTIME_ENV_FILE="$ARTIFACT_DIR/runtime.env"
cp "$SOURCE_ENV_FILE" "$RESOLVED_ENV_FILE"
cat >> "$RESOLVED_ENV_FILE" <<EOF

# Auto-resolved local production testing defaults.
PROJECT_DATABASE_NAME=$PROJECT_DATABASE_NAME
POSTGRES_DB=$POSTGRES_DB
POSTGRES_USER=$POSTGRES_USER
POSTGRES_PASSWORD=$POSTGRES_PASSWORD
DATABASE_URL=$DATABASE_URL
APP_IMAGE=$APP_IMAGE
DBT_IMAGE=$DBT_IMAGE
API_KEYS=${API_KEYS:-}
API_KEY_HASHES=${API_KEY_HASHES:-}
API_KEY_SECRET_PATH=${API_KEY_SECRET_PATH:-}
API_KEY_TABLE=${API_KEY_TABLE:-}
API_ROLE_SCOPES='${API_ROLE_SCOPES:-}'
RATE_LIMIT_REDIS_DSN=${RATE_LIMIT_REDIS_DSN:-}
TRUSTED_PROXY_SOURCES=${TRUSTED_PROXY_SOURCES:-}
API_ALLOWED_CIDRS=${API_ALLOWED_CIDRS:-}
API_CLIENT_CIDR_ENFORCE_ENABLED=${API_CLIENT_CIDR_ENFORCE_ENABLED:-}
DDOS_PROTECTION_MODE=${DDOS_PROTECTION_MODE:-}
INGRESS_MTLS_REQUIRED=${INGRESS_MTLS_REQUIRED:-}
WAF_POLICY_VERSION=${WAF_POLICY_VERSION:-}
METRICS_ENABLED=${METRICS_ENABLED:-}
OTEL_EXPORTER_OTLP_METRICS_ENDPOINT=${OTEL_EXPORTER_OTLP_METRICS_ENDPOINT:-}
OTEL_EXPORTER_OTLP_ENDPOINT=${OTEL_EXPORTER_OTLP_ENDPOINT:-}
PRODUCTION_API_BASE_URL=$PRODUCTION_API_BASE_URL
PRODUCTION_API_KEY=$PRODUCTION_API_KEY
PRODUCTION_TLS_CA_FILE=${PRODUCTION_TLS_CA_FILE:-}
PRODUCTION_TLS_CERT_FILE=${PRODUCTION_TLS_CERT_FILE:-}
PRODUCTION_TLS_KEY_FILE=${PRODUCTION_TLS_KEY_FILE:-}
RUN_ID=$RUN_ID
RUN_DATE=$RUN_DATE
RANGE_START_DATE=$RANGE_START_DATE
RANGE_END_DATE=$RANGE_END_DATE
RANGE_ANCHOR_RUN_ID=$RANGE_ANCHOR_RUN_ID
RANGE_ANCHOR_RUN_DATE=$RANGE_ANCHOR_RUN_DATE
PROMETHEUS_BASE_URL=$PROMETHEUS_BASE_URL
ALERTMANAGER_BASE_URL=$ALERTMANAGER_BASE_URL
GRAFANA_BASE_URL=$GRAFANA_BASE_URL
GRAFANA_ADMIN_USER=$GRAFANA_ADMIN_USER
GRAFANA_ADMIN_PASSWORD=$GRAFANA_ADMIN_PASSWORD
EXPECTED_ALERTMANAGER_RECEIVERS=$EXPECTED_ALERTMANAGER_RECEIVERS
API_HEALTH_PATH=$API_HEALTH_PATH
API_READY_PATH=$API_READY_PATH
EOF
cp "$RESOLVED_ENV_FILE" "$RUNTIME_ENV_FILE"
sed -i -E \
  -e 's/^(POSTGRES_PASSWORD)=.*/\1=[REDACTED]/' \
  -e 's/^(DATABASE_URL)=.*/\1=[REDACTED]/' \
  -e 's/^(API_KEYS)=.*/\1=[REDACTED]/' \
  -e 's/^(API_KEY_HASHES)=.*/\1=[REDACTED]/' \
  -e 's/^(PRODUCTION_API_KEY)=.*/\1=[REDACTED]/' \
  -e 's/^(GRAFANA_ADMIN_PASSWORD)=.*/\1=[REDACTED]/' \
  "$RUNTIME_ENV_FILE"
ENV_FILE="$RESOLVED_ENV_FILE"

CURL_TLS_ARGS=()
[[ -n "$PRODUCTION_TLS_CA_FILE" ]] && CURL_TLS_ARGS+=(--cacert "$PRODUCTION_TLS_CA_FILE")
[[ -n "$PRODUCTION_TLS_CERT_FILE" ]] && CURL_TLS_ARGS+=(--cert "$PRODUCTION_TLS_CERT_FILE")
[[ -n "$PRODUCTION_TLS_KEY_FILE" ]] && CURL_TLS_ARGS+=(--key "$PRODUCTION_TLS_KEY_FILE")

COMPOSE=(docker compose --env-file "$ENV_FILE" -f docker-compose.prod.yaml)
CORE_SERVICES=(db api ingress prometheus alertmanager node_exporter postgres_exporter redis_exporter otel-collector tempo grafana)
BASE_STARTUP_SERVICES=(db redis node_exporter postgres_exporter redis_exporter tempo otel-collector)
RECREATED_STARTUP_SERVICES=(api ingress prometheus alertmanager grafana)

cleanup() {
  local exit_code="$1"
  step_log "Writing final compose artifacts"
  capture_final_compose_artifacts
  if [[ "$SKIP_CLEANUP" == true ]]; then
    step_log "Skipping cleanup because --skip-cleanup was set"
    rm -f "$RESOLVED_ENV_FILE"
    return "$exit_code"
  fi
  step_log "Shutting down production compose resources"
  "${COMPOSE[@]}" down -v --remove-orphans || log_warn "production compose cleanup failed"
  rm -f "$RESOLVED_ENV_FILE"
  return "$exit_code"
}
trap 'exit_code=$?; cleanup "$exit_code"; exit "$exit_code"' EXIT

compose_run_job() {
  local service="$1"
  local artifact="$2"
  shift 2
  run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" DBT_RUN_SELECTION_MODE="$DBT_RUN_SELECTION_MODE" DBT_RANGE_START_DATE="$DBT_RANGE_START_DATE" DBT_RANGE_END_DATE="$DBT_RANGE_END_DATE" "${COMPOSE[@]}" run --rm "$@" "$service" | tee "$artifact"
}

http_status_check() {
  local url="$1"
  local body_file="$2"
  local headers_file="$3"
  local http_code
  http_code="$(curl --silent --show-error --location -D "$headers_file" -o "$body_file" -w '%{http_code}' "${CURL_TLS_ARGS[@]}" -H "X-API-Key: ${PRODUCTION_API_KEY}" "$url")"
  printf '%s\n' "$http_code" > "${body_file}.http_code"
  [[ "$http_code" == "200" ]] || die "HTTP verification failed for $url (status=$http_code)"
}

step_log "Artifact directory: $ARTIFACT_DIR"
step_log "Using source env file: $SOURCE_ENV_FILE"
step_log "Using runtime env file: $ENV_FILE"
step_log "Using RUN_DATE=$RUN_DATE RUN_ID=$RUN_ID"
step_log "Using DBT_RUN_SELECTION_MODE=$DBT_RUN_SELECTION_MODE DBT_RANGE_START_DATE=${DBT_RANGE_START_DATE:-<unset>} DBT_RANGE_END_DATE=${DBT_RANGE_END_DATE:-<unset>}"
step_log "Using range-prep window $RANGE_START_DATE..$RANGE_END_DATE with range anchor RUN_ID=$RANGE_ANCHOR_RUN_ID RUN_DATE=$RANGE_ANCHOR_RUN_DATE"
step_log "Using production ingress URL: $PRODUCTION_API_BASE_URL"
printf "run_date=%s
run_id=%s
dbt_run_selection_mode=%s
dbt_range_start_date=%s
dbt_range_end_date=%s
range_start_date=%s
range_end_date=%s
range_anchor_run_id=%s
range_anchor_run_date=%s
production_api_base_url=%s
" "$RUN_DATE" "$RUN_ID" "$DBT_RUN_SELECTION_MODE" "${DBT_RANGE_START_DATE:-}" "${DBT_RANGE_END_DATE:-}" "$RANGE_START_DATE" "$RANGE_END_DATE" "$RANGE_ANCHOR_RUN_ID" "$RANGE_ANCHOR_RUN_DATE" "$PRODUCTION_API_BASE_URL" > "$ARTIFACT_DIR/run_context.txt"

run_preflight_stage() {
  run make preflight-production ENV_FILE="$ENV_FILE" | tee "$ARTIFACT_DIR/preflight_output.txt"
}

run_db_ready_stage() {
  if [[ "$SKIP_STARTUP" != true ]]; then
    run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" up -d --wait "${BASE_STARTUP_SERVICES[@]}"
    run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" up -d --wait --force-recreate "${RECREATED_STARTUP_SERVICES[@]}"
  fi
  run "${COMPOSE[@]}" ps | tee "$ARTIFACT_DIR/compose_ps.txt"
  run "${COMPOSE[@]}" logs --timestamps --tail=200 "${CORE_SERVICES[@]}" > "$ARTIFACT_DIR/compose_logs.txt"
  run "${COMPOSE[@]}" exec -T db pg_isready -h 127.0.0.1 -p 5432 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" | tee "$ARTIFACT_DIR/db_ready.txt"
}

run_migrate_stage() {
  compose_run_job migrate "$ARTIFACT_DIR/migrate_output.txt" --no-deps
  run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" run --rm --no-deps --entrypoint bash migrate -lc '/opt/venv/bin/alembic current' | tee "$ARTIFACT_DIR/alembic_current.txt"
}

run_seed_stage() {
  local app_customer_count
  local source_customers_relation
  app_customer_count="$("${COMPOSE[@]}" exec -T db psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Atc 'select count(*) from app.customers')"
  if [[ "${app_customer_count:-0}" != "0" ]]; then
    step_log "Skipping seed step because app.customers already contains ${app_customer_count} rows"
    return 0
  fi

  source_customers_relation="$("${COMPOSE[@]}" exec -T db psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Atc "select coalesce(to_regclass('public.customers')::text, '')")"
  if [[ -z "$source_customers_relation" ]]; then
    step_log "Base Northwind source tables are missing; restoring /app/northwind.sql into ${POSTGRES_DB}"
    run "${COMPOSE[@]}" exec -T db psql -v ON_ERROR_STOP=1 --single-transaction -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -f /app/northwind.sql | tee "$ARTIFACT_DIR/northwind_restore_output.txt"
    step_log "Reapplying migrations after Northwind dataset restore"
    compose_run_job migrate "$ARTIFACT_DIR/migrate_after_restore_output.txt" --no-deps
  fi

  step_log "App schema is empty; seeding production-test source data"
  run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" run --rm --no-deps --entrypoint /opt/venv/bin/python migrate -m scripts.pipeline.seed_app --dsn "${DATABASE_URL}" --force | tee "$ARTIFACT_DIR/seed_output.txt"
}

run_simulate_day_stage() {
  local current_day_orders current_day_movements
  current_day_orders="$("${COMPOSE[@]}" exec -T db psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Atc "select count(*) from app.orders where order_ts::date = date '${RUN_DATE}'")"
  current_day_movements="$("${COMPOSE[@]}" exec -T db psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Atc "select count(*) from app.inventory_movements where movement_ts::date = date '${RUN_DATE}'")"
  if [[ "${current_day_orders:-0}" != "0" && "${current_day_movements:-0}" != "0" ]]; then
    step_log "Skipping simulate-day because app.orders=${current_day_orders} and app.inventory_movements=${current_day_movements} already contain ${RUN_DATE} activity"
    return 0
  fi

  step_log "Generating current-day app activity for run_date ${RUN_DATE}"
  run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" run --rm --no-deps --entrypoint /opt/venv/bin/python migrate -m scripts.pipeline.simulate_app_day --dsn "${DATABASE_URL}" --run-date "$RUN_DATE" | tee "$ARTIFACT_DIR/simulate_day_output.txt"
}

run_ingest_stage() {
  local bootstrap_watermark_start bootstrap_watermark_tables
  bootstrap_watermark_start="1970-01-01T00:00:00+00:00"
  bootstrap_watermark_tables="app.customers,app.products,app.orders,app.order_items,app.inventory_movements"
  step_log "Running bootstrap ingest with watermark override ${bootstrap_watermark_start} for ${bootstrap_watermark_tables}"
  run env \
    RUN_ID="$RUN_ID" \
    RUN_DATE="$RUN_DATE" \
    "${COMPOSE[@]}" run --rm --no-deps \
    -e WATERMARK_OVERRIDE_START="$bootstrap_watermark_start" \
    -e WATERMARK_OVERRIDE_TABLES="$bootstrap_watermark_tables" \
    -e ALLOW_FUTURE_WATERMARK_OVERRIDE=false \
    ingest | tee "$ARTIFACT_DIR/ingest_output.txt"
  run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" run --rm --no-deps observability_state | tee "$ARTIFACT_DIR/observability_state_after_ingest.txt"
}

run_dbt_run_stage() {
  compose_run_job dbt_run "$ARTIFACT_DIR/dbt_run_output.txt" --no-deps
  run env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" run --rm --no-deps observability_state | tee "$ARTIFACT_DIR/observability_state_after_dbt.txt"
}

run_dbt_smoke_stage() {
  compose_run_job dbt_smoke "$ARTIFACT_DIR/dbt_smoke_output.txt" --no-deps
}

range_dates_inclusive() {
  python3 - <<'PY' "$RANGE_START_DATE" "$RANGE_END_DATE"
from datetime import date, timedelta
import sys

start = date.fromisoformat(sys.argv[1])
end = date.fromisoformat(sys.argv[2])
cursor = start
while cursor <= end:
    print(cursor.isoformat())
    cursor += timedelta(days=1)
PY
}

assert_production_range_pipeline_runs_ready() {
  local success_count
  success_count="$(env RUN_ID="$RUN_ID" RUN_DATE="$RUN_DATE" "${COMPOSE[@]}" exec -T db psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Atc "select count(*) from raw.pipeline_runs where status = 'SUCCESS' and run_date between date '${RANGE_START_DATE}' and date '${RANGE_END_DATE}'")"
  if [[ "${success_count:-0}" -lt 1 ]]; then
    die "[dbt-range-prod-prep][error] no SUCCESS raw.pipeline_runs rows found in [${RANGE_START_DATE}, ${RANGE_END_DATE}]. Run production-ingest for this window before range dbt."
  fi
  step_log "dbt-range-prod-prep validation passed: SUCCESS pipeline_runs rows in window=${success_count}"
}

run_dbt_range_prod_prep_stage() {
  local range_day
  local range_run_id
  local range_watermark_start
  local range_watermark_tables
  local range_window_file

  range_watermark_start="1970-01-01T00:00:00+00:00"
  range_watermark_tables="app.customers,app.products,app.orders,app.order_items,app.inventory_movements"
  range_window_file="$ARTIFACT_DIR/dbt_range_prod_prep_context.txt"

  step_log "Running production range prep for ${RANGE_START_DATE}..${RANGE_END_DATE}"
  run make production-seed ENV_FILE="$ENV_FILE" PROD_RUN_ID="$RUN_ID" PROD_RUN_DATE="$RUN_DATE"

  while IFS= read -r range_day; do
    [[ -n "$range_day" ]] || continue
    range_run_id="${RUN_ID}-range-${range_day}"
    step_log "Preparing range pipeline run for run_date=${range_day} run_id=${range_run_id}"
    run env \
      RUN_ID="$range_run_id" \
      RUN_DATE="$range_day" \
      DBT_RUN_SELECTION_MODE=single \
      DBT_RANGE_START_DATE= \
      DBT_RANGE_END_DATE= \
      "${COMPOSE[@]}" run --rm --no-deps \
      -e WATERMARK_OVERRIDE_START="$range_watermark_start" \
      -e WATERMARK_OVERRIDE_TABLES="$range_watermark_tables" \
      -e ALLOW_FUTURE_WATERMARK_OVERRIDE=false \
      ingest | tee "$ARTIFACT_DIR/ingest_range_${range_day}.txt"
  done < <(range_dates_inclusive)

  # Anchor run_id/run_date must exist for production dbt_run status persistence contract.
  run env \
    RUN_ID="$RANGE_ANCHOR_RUN_ID" \
    RUN_DATE="$RANGE_ANCHOR_RUN_DATE" \
    DBT_RUN_SELECTION_MODE=single \
    DBT_RANGE_START_DATE= \
    DBT_RANGE_END_DATE= \
    "${COMPOSE[@]}" run --rm --no-deps \
    -e WATERMARK_OVERRIDE_START="$range_watermark_start" \
    -e WATERMARK_OVERRIDE_TABLES="$range_watermark_tables" \
    -e ALLOW_FUTURE_WATERMARK_OVERRIDE=false \
    ingest | tee "$ARTIFACT_DIR/ingest_range_anchor_${RANGE_ANCHOR_RUN_DATE}.txt"

  assert_production_range_pipeline_runs_ready
  printf "stage=dbt-range-prod-prep
range_start_date=%s
range_end_date=%s
range_anchor_run_id=%s
range_anchor_run_date=%s
" "$RANGE_START_DATE" "$RANGE_END_DATE" "$RANGE_ANCHOR_RUN_ID" "$RANGE_ANCHOR_RUN_DATE" > "$range_window_file"
}

run_dbt_range_run_stage() {
  step_log "Running production dbt range run for ${RANGE_START_DATE}..${RANGE_END_DATE} (anchor ${RANGE_ANCHOR_RUN_ID}/${RANGE_ANCHOR_RUN_DATE})"
  run env \
    RUN_ID="$RANGE_ANCHOR_RUN_ID" \
    RUN_DATE="$RANGE_ANCHOR_RUN_DATE" \
    DBT_RUN_SELECTION_MODE=range \
    DBT_RANGE_START_DATE="$RANGE_START_DATE" \
    DBT_RANGE_END_DATE="$RANGE_END_DATE" \
    "${COMPOSE[@]}" run --rm --no-deps dbt_run | tee "$ARTIFACT_DIR/dbt_range_run_output.txt"
  run env RUN_ID="$RANGE_ANCHOR_RUN_ID" RUN_DATE="$RANGE_ANCHOR_RUN_DATE" "${COMPOSE[@]}" run --rm --no-deps observability_state | tee "$ARTIFACT_DIR/observability_state_after_dbt_range.txt"
}

run_dbt_range_smoke_stage() {
  step_log "Running production dbt range smoke for ${RANGE_START_DATE}..${RANGE_END_DATE} (anchor ${RANGE_ANCHOR_RUN_ID}/${RANGE_ANCHOR_RUN_DATE})"
  run env \
    RUN_ID="$RANGE_ANCHOR_RUN_ID" \
    RUN_DATE="$RANGE_ANCHOR_RUN_DATE" \
    DBT_RUN_SELECTION_MODE=range \
    DBT_RANGE_START_DATE="$RANGE_START_DATE" \
    DBT_RANGE_END_DATE="$RANGE_END_DATE" \
    "${COMPOSE[@]}" run --rm --no-deps dbt_smoke | tee "$ARTIFACT_DIR/dbt_range_smoke_output.txt"
}

run_api_transformed_smoke_stage() {
  VERIFY_API_SMOKE_CMD=(python3 scripts/ops/verify_transformed_api_smoke.py --base-url "$PRODUCTION_API_BASE_URL" --api-key "$PRODUCTION_API_KEY" --expected-run-id "$RANGE_ANCHOR_RUN_ID" --expected-run-date "$RANGE_ANCHOR_RUN_DATE")
  [[ -n "$PRODUCTION_TLS_CA_FILE" ]] && VERIFY_API_SMOKE_CMD+=(--cacert "$PRODUCTION_TLS_CA_FILE")
  [[ -n "$PRODUCTION_TLS_CERT_FILE" ]] && VERIFY_API_SMOKE_CMD+=(--cert "$PRODUCTION_TLS_CERT_FILE")
  [[ -n "$PRODUCTION_TLS_KEY_FILE" ]] && VERIFY_API_SMOKE_CMD+=(--key "$PRODUCTION_TLS_KEY_FILE")
  run "${VERIFY_API_SMOKE_CMD[@]}" | tee "$ARTIFACT_DIR/api_transformed_smoke.txt"
}

run_ingress_tls_proxy_stage() {
  local health_url ready_url server_host server_port
  health_url="${PRODUCTION_API_BASE_URL%/}${API_HEALTH_PATH}"
  ready_url="${PRODUCTION_API_BASE_URL%/}${API_READY_PATH}"
  http_status_check "$health_url" "$ARTIFACT_DIR/health_body.txt" "$ARTIFACT_DIR/health_headers.txt"
  http_status_check "$ready_url" "$ARTIFACT_DIR/ready_body.txt" "$ARTIFACT_DIR/ready_headers.txt"
  run curl --fail --show-error --silent --location -D "$ARTIFACT_DIR/protected_ping_headers.txt" -o "$ARTIFACT_DIR/protected_ping.json" "${CURL_TLS_ARGS[@]}" -H "X-API-Key: ${PRODUCTION_API_KEY}" "${PRODUCTION_API_BASE_URL%/}/api/v1/protected/ping"
  server_host="$(python3 - <<'PY' "$PRODUCTION_API_BASE_URL"
from urllib.parse import urlparse
import sys
parsed = urlparse(sys.argv[1])
print(parsed.hostname or 'localhost')
PY
)"
  server_port="$(python3 - <<'PY' "$PRODUCTION_API_BASE_URL"
from urllib.parse import urlparse
import sys
parsed = urlparse(sys.argv[1])
print(parsed.port or (443 if parsed.scheme == 'https' else 80))
PY
)"
  TLS_SCLIENT_CMD=(openssl s_client -connect "${server_host}:${server_port}" -servername "$server_host")
  [[ -n "$PRODUCTION_TLS_CA_FILE" ]] && TLS_SCLIENT_CMD+=(-CAfile "$PRODUCTION_TLS_CA_FILE")
  [[ -n "$PRODUCTION_TLS_CERT_FILE" ]] && TLS_SCLIENT_CMD+=(-cert "$PRODUCTION_TLS_CERT_FILE")
  [[ -n "$PRODUCTION_TLS_KEY_FILE" ]] && TLS_SCLIENT_CMD+=(-key "$PRODUCTION_TLS_KEY_FILE")
  run bash -lc "printf '' | $(printf '%q ' "${TLS_SCLIENT_CMD[@]}") > $(printf '%q' "$ARTIFACT_DIR/tls_handshake.txt") 2>&1"
}

run_observability_alerts_stage() {
  run python3 scripts/ops/verify_production_observability.py \
    --prometheus-url "$PROMETHEUS_BASE_URL" \
    --alertmanager-url "$ALERTMANAGER_BASE_URL" \
    --expected-run-id "$RANGE_ANCHOR_RUN_ID" \
    --expected-run-date "$RANGE_ANCHOR_RUN_DATE" \
    --expected-receivers "$EXPECTED_ALERTMANAGER_RECEIVERS" \
    --artifact-dir "$ARTIFACT_DIR/observability" \
    | tee "$ARTIFACT_DIR/observability_verification.txt"
}

run_trace_observability_smoke_stage() {
  local trace_smoke_dir
  local collector_up_query
  local collector_up_json
  local trace_cmd
  trace_smoke_dir="$ARTIFACT_DIR/trace-smoke"
  collector_up_query='up{job="otel_collector"}'
  collector_up_json="$trace_smoke_dir/prometheus_otel_collector_up.json"
  mkdir -p "$trace_smoke_dir"

  step_log "CMD: curl --fail --show-error --silent --get --data-urlencode query=$collector_up_query $PROMETHEUS_BASE_URL/api/v1/query > $collector_up_json"
  curl --fail --show-error --silent --get \
    --data-urlencode "query=$collector_up_query" \
    "$PROMETHEUS_BASE_URL/api/v1/query" > "$collector_up_json"

  if jq -e '.status == "success" and any(.data.result[]?; ((.value[1] // "0") | tonumber) > 0)' "$collector_up_json" >/dev/null; then
    trace_cmd=(
      python3 scripts/ops/verify_trace_pipeline_smoke.py
      --prometheus-url "$PROMETHEUS_BASE_URL"
      --api-base-url "$PRODUCTION_API_BASE_URL"
      --api-key "$PRODUCTION_API_KEY"
      --artifact-dir "$trace_smoke_dir"
      --service-name backend-data-platform-api
      --route /api/v1/protected/ping
    )
    [[ -n "$PRODUCTION_TLS_CA_FILE" ]] && trace_cmd+=(--ca-file "$PRODUCTION_TLS_CA_FILE")
    [[ -n "$PRODUCTION_TLS_CERT_FILE" ]] && trace_cmd+=(--cert-file "$PRODUCTION_TLS_CERT_FILE")
    [[ -n "$PRODUCTION_TLS_KEY_FILE" ]] && trace_cmd+=(--key-file "$PRODUCTION_TLS_KEY_FILE")
    run "${trace_cmd[@]}" | tee "$ARTIFACT_DIR/trace_pipeline_smoke.txt"
  else
    die "Trace smoke failed: otel_collector is not present/up in this production mode stack."
  fi

  run ./scripts/ops/verify_alert_pipeline.sh \
    --alertmanager-url "$ALERTMANAGER_BASE_URL" \
    --expected-receivers "$EXPECTED_ALERTMANAGER_RECEIVERS" \
    --alert-name TraceAlertPipelineSmoke \
    --summary "Trace alert pipeline smoke test" \
    --description "Automated trace alert route verification for deployment pipeline." \
    --service backend-data-platform-api \
    --team platform-observability \
    --severity warning \
    --artifact-dir "$ARTIFACT_DIR/alertmanager-trace" \
    | tee "$ARTIFACT_DIR/alertmanager_trace_verify_stdout.txt"
}

run_grafana_observability_smoke_stage() {
  local grafana_smoke_dir
  local grafana_health_json

  grafana_smoke_dir="$ARTIFACT_DIR/grafana-smoke"
  grafana_health_json="$grafana_smoke_dir/grafana_health_probe.json"
  mkdir -p "$grafana_smoke_dir"

  step_log "CMD: curl --fail --show-error --silent --retry 20 --retry-delay 1 --retry-connrefused --user [REDACTED]:[REDACTED] $GRAFANA_BASE_URL/api/health > $grafana_health_json"
  if curl --fail --show-error --silent \
    --retry 20 --retry-delay 1 --retry-connrefused \
    --user "${GRAFANA_ADMIN_USER}:${GRAFANA_ADMIN_PASSWORD}" \
    "$GRAFANA_BASE_URL/api/health" > "$grafana_health_json"; then
    run env \
      GRAFANA_ADMIN_USER="$GRAFANA_ADMIN_USER" \
      GRAFANA_ADMIN_PASSWORD="$GRAFANA_ADMIN_PASSWORD" \
      python3 scripts/ops/verify_grafana_dashboards_smoke.py \
        --grafana-url "$GRAFANA_BASE_URL" \
        --artifact-dir "$grafana_smoke_dir" \
        --service-name backend-data-platform-api \
      | tee "$ARTIFACT_DIR/grafana_dashboard_smoke.txt"
  else
    die "Grafana smoke failed: Grafana is not reachable/authenticated at $GRAFANA_BASE_URL."
  fi
}

run_alert_delivery_spike_stage() {
  local spike_dir
  local before_json
  local after_json
  local report_json
  local verify_report_json
  local query
  local poll_interval_seconds
  local timeout_seconds
  local deadline
  local all_incremented
  local enforce_prom_counter
  local verify_status
  local verify_smoke_id
  local verify_actual_receivers
  local baseline_total
  local current_total
  local counter_delta
  spike_dir="$ARTIFACT_DIR/alert-delivery"
  before_json="$spike_dir/prometheus_alertmanager_notifications_before.json"
  after_json="$spike_dir/prometheus_alertmanager_notifications_after.json"
  report_json="$spike_dir/alert_delivery_spike_report.json"
  verify_report_json="$ARTIFACT_DIR/alertmanager/verify_alert_pipeline_report.json"
  query='sum(alertmanager_notifications_total{job="alertmanager"})'
  poll_interval_seconds="${ALERT_DELIVERY_SPIKE_POLL_INTERVAL_SECONDS:-5}"
  timeout_seconds="${ALERT_DELIVERY_SPIKE_TIMEOUT_SECONDS:-90}"
  enforce_prom_counter="${ALERT_DELIVERY_SPIKE_REQUIRE_PROM_COUNTER:-true}"
  all_incremented="false"
  mkdir -p "$spike_dir"

  step_log "CMD: curl --fail --show-error --silent --get --data-urlencode query=$query $PROMETHEUS_BASE_URL/api/v1/query > $before_json"
  curl --fail --show-error --silent --get \
    --data-urlencode "query=$query" \
    "$PROMETHEUS_BASE_URL/api/v1/query" > "$before_json"
  jq -e '.status == "success"' "$before_json" >/dev/null || die "Prometheus baseline query failed for alert-delivery spike"
  baseline_total="$(jq -r '((.data.result[0].value[1] // "0") | tonumber)' "$before_json")"
  current_total="$baseline_total"

  run ./scripts/ops/verify_alert_pipeline.sh \
    --alertmanager-url "$ALERTMANAGER_BASE_URL" \
    --expected-receivers "$EXPECTED_ALERTMANAGER_RECEIVERS" \
    --alert-name MetricsAlertPipelineSmoke \
    --summary "Metrics alert pipeline smoke test" \
    --description "Automated metrics alert route verification for deployment pipeline." \
    --service backend-data-platform-api \
    --team platform-observability \
    --severity warning \
    --artifact-dir "$ARTIFACT_DIR/alertmanager" \
    | tee "$ARTIFACT_DIR/alertmanager_verify_stdout.txt"
  verify_status="$(jq -r '.status // ""' "$verify_report_json" 2>/dev/null || true)"
  verify_smoke_id="$(jq -r '.smoke_id // ""' "$verify_report_json" 2>/dev/null || true)"
  verify_actual_receivers="$(jq -r '(.actual_receivers // []) | join(",")' "$verify_report_json" 2>/dev/null || true)"

  if [[ "$verify_status" == "passed" ]]; then
    step_log "Alert smoke delivered successfully (smoke_id=${verify_smoke_id:-unknown}, receivers=${verify_actual_receivers:-unknown})."
  else
    step_log "Alert smoke verification status=${verify_status:-unknown} (smoke_id=${verify_smoke_id:-unknown})."
  fi

  if [[ "$verify_status" == "passed" ]] && ! is_truthy "$enforce_prom_counter"; then
    step_log "Alert pipeline verification passed; skipping strict Prometheus counter polling because ALERT_DELIVERY_SPIKE_REQUIRE_PROM_COUNTER=false."
    step_log "CMD: curl --fail --show-error --silent --get --data-urlencode query=$query $PROMETHEUS_BASE_URL/api/v1/query > $after_json"
    curl --fail --show-error --silent --get \
      --data-urlencode "query=$query" \
      "$PROMETHEUS_BASE_URL/api/v1/query" > "$after_json"
    jq -e '.status == "success"' "$after_json" >/dev/null || die "Prometheus follow-up query failed for alert-delivery spike"
    current_total="$(jq -r '((.data.result[0].value[1] // "0") | tonumber)' "$after_json")"
    all_incremented="$(jq -n -r --argjson baseline "$baseline_total" --argjson current "$current_total" '$current > $baseline')"
  else
    deadline=$(( $(date +%s) + timeout_seconds ))
    while [[ $(date +%s) -le $deadline ]]; do
      step_log "CMD: curl --fail --show-error --silent --get --data-urlencode query=$query $PROMETHEUS_BASE_URL/api/v1/query > $after_json"
      curl --fail --show-error --silent --get \
        --data-urlencode "query=$query" \
        "$PROMETHEUS_BASE_URL/api/v1/query" > "$after_json"
      jq -e '.status == "success"' "$after_json" >/dev/null || die "Prometheus follow-up query failed for alert-delivery spike"
      current_total="$(jq -r '((.data.result[0].value[1] // "0") | tonumber)' "$after_json")"
      all_incremented="$(jq -n -r --argjson baseline "$baseline_total" --argjson current "$current_total" '$current > $baseline')"

      if [[ "$all_incremented" == "true" ]]; then
        break
      fi
      sleep "$poll_interval_seconds"
    done
  fi

  jq -n \
    --arg expected_receivers "$EXPECTED_ALERTMANAGER_RECEIVERS" \
    --arg smoke_id "$(jq -r '.smoke_id // empty' "$verify_report_json")" \
    --arg timed_out "$([[ "$all_incremented" == "true" ]] && echo false || echo true)" \
    --arg enforce_prom_counter "$enforce_prom_counter" \
    --arg query "$query" \
    --argjson baseline_total "$baseline_total" \
    --argjson current_total "$current_total" '
    ($expected_receivers | split(",") | map(gsub("^\\s+|\\s+$"; "") | select(length > 0))) as $expected
    | {
        status: (
          if ($timed_out == "true" and ($enforce_prom_counter | ascii_downcase) == "true") then "failed"
          elif ($timed_out == "true") then "passed_with_warning"
          else "passed"
          end
        ),
        smoke_id: $smoke_id,
        query: $query,
        expected_receivers: $expected,
        baseline_total: $baseline_total,
        current_total: $current_total,
        delta_total: ($current_total - $baseline_total),
        enforce_prom_counter: (($enforce_prom_counter | ascii_downcase) == "true")
      }
    ' > "$report_json"

  if [[ "$all_incremented" != "true" ]]; then
    if is_truthy "$enforce_prom_counter"; then
      die "Alert-delivery spike failed: alertmanager_notifications_total did not increment before timeout (${timeout_seconds}s)"
    fi
    log_warn "Alert-delivery spike counter did not increment before timeout (${timeout_seconds}s), but verify_alert_pipeline passed and ALERT_DELIVERY_SPIKE_REQUIRE_PROM_COUNTER=false; continuing."
  fi

  counter_delta="$(jq -n --argjson baseline "$baseline_total" --argjson current "$current_total" '($current - $baseline)')"
  step_log "Alert-delivery summary: verify_status=${verify_status:-unknown} counter_baseline=${baseline_total} counter_current=${current_total} counter_delta=${counter_delta} report=${report_json}"
}

run_artifact_capture_stage() {
  capture_final_compose_artifacts
}
execute_stage preflight run_preflight_stage
execute_stage db-ready run_db_ready_stage
execute_stage migrate run_migrate_stage
execute_stage seed run_seed_stage
execute_stage simulate-day run_simulate_day_stage
execute_stage ingest run_ingest_stage
execute_stage dbt-run run_dbt_run_stage
execute_stage dbt-smoke run_dbt_smoke_stage
execute_stage dbt-range-prod-prep run_dbt_range_prod_prep_stage
execute_stage dbt-range-run run_dbt_range_run_stage
execute_stage dbt-range-smoke run_dbt_range_smoke_stage
execute_stage api-transformed-data-smoke run_api_transformed_smoke_stage
execute_stage ingress-tls-proxy run_ingress_tls_proxy_stage
if [[ "$SKIP_OBSERVABILITY" != true ]]; then
  execute_stage observability-alerts run_observability_alerts_stage
  execute_stage trace-observability-smoke run_trace_observability_smoke_stage
  execute_stage grafana-observability-smoke run_grafana_observability_smoke_stage
  execute_stage alert-delivery-spike run_alert_delivery_spike_stage
else
  write_stage_status observability-alerts skipped "--skip-observability was set"
  append_stage_summary observability-alerts skipped
  write_stage_status trace-observability-smoke skipped "--skip-observability was set"
  append_stage_summary trace-observability-smoke skipped
  write_stage_status grafana-observability-smoke skipped "--skip-observability was set"
  append_stage_summary grafana-observability-smoke skipped
  write_stage_status alert-delivery-spike skipped "--skip-observability was set"
  append_stage_summary alert-delivery-spike skipped
fi
execute_stage artifact-capture run_artifact_capture_stage

step_log "Production core testing-plan workflow completed"
