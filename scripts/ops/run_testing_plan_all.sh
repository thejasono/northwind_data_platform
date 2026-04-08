#!/usr/bin/env bash
set -euo pipefail
set -E

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
LOCAL_VENV_DIR="${REPO_ROOT}/.venv"

if [[ ! -x "${LOCAL_VENV_DIR}/bin/python" ]]; then
  die "missing local virtualenv at ${LOCAL_VENV_DIR}; run 'make venv-bootstrap' from repo root"
fi
export VIRTUAL_ENV="${LOCAL_VENV_DIR}"
export PATH="${LOCAL_VENV_DIR}/bin:${PATH}"

usage() {
  cat <<'USAGE'
Usage: ./scripts/ops/run_testing_plan_all.sh [options]

Runs the canonical local testing-plan workflow end to end.

Host requirements: docker, docker compose, curl, make, tee, and python (or python3) must be installed and available on PATH.

Default stage order:
  baseline -> seed -> simulate-day -> historical-backfill-reset ->
  historical-backfill (including downstream dbt-run + dbt-test) ->
  dbt-range-local-prep -> dbt-range-local (dbt-run + dbt-test in range mode) ->
  observability -> ordered-tests -> failure-drills

Options:
  --env-file PATH                    Env file to source and pass to Compose/make preflight (default: .env.local)
  --run-date DATE                    Canonical UTC run date/reset window/backfill window (YYYY-MM-DD; default: current UTC date)
  --simulate-day DATE                Override simulate-day date (defaults to --run-date)
  --start-date DATE                  Override historical backfill/reset start date (defaults to --run-date)
  --end-date DATE                    Override historical backfill/reset end date (defaults to --start-date)
  --watermark-override-start TS      Historical backfill watermark override start timestamp
  --watermark-override-tables LIST   Historical backfill watermark override table list
  --reset-pipeline-state             Set RESET_PIPELINE_STATE=true for the bounded backfill reset
  --from-stage NAME                  Start at a specific stage name
  --to-stage NAME                    Stop after a specific stage name
  --skip-stage NAME                  Skip a specific stage (repeatable)
  --skip-cleanup                     Leave Compose stacks in place
  --artifact-dir DIR                 Artifact directory (default: testing-plan-artifacts/<utc-ts>)
  -h, --help                         Show this help text

Non-default/manual-only stages available via --from-stage/--skip-stage targeting:
  firewall, single-run-bootstrap
USAGE
}

step_log() {
  log_info "$@"
}

run() {
  step_log "CMD: $*"
  "$@"
}

ENV_FILE=".env.local"
RUN_DATE="$(date -u +%F)"
SIMULATE_DAY=""
START_DATE=""
END_DATE=""
WATERMARK_OVERRIDE_START=""
WATERMARK_OVERRIDE_TABLES=""
RESET_PIPELINE_STATE=false
RUN_SINGLE_BOOTSTRAP=false
ALLOW_FUTURE_WATERMARK=false
RUN_FIREWALL=false
SKIP_CLEANUP=false
ARTIFACT_DIR="testing-plan-artifacts/$(date -u +%Y%m%dT%H%M%SZ)"
FROM_STAGE=""
TO_STAGE=""
declare -a SKIP_STAGES=()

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
    --simulate-day)
      [[ $# -ge 2 ]] || usage_error "--simulate-day requires a value" usage
      SIMULATE_DAY="$2"
      shift 2
      ;;
    --start-date)
      [[ $# -ge 2 ]] || usage_error "--start-date requires a value" usage
      START_DATE="$2"
      shift 2
      ;;
    --end-date)
      [[ $# -ge 2 ]] || usage_error "--end-date requires a value" usage
      END_DATE="$2"
      shift 2
      ;;
    --watermark-override-start)
      [[ $# -ge 2 ]] || usage_error "--watermark-override-start requires a value" usage
      WATERMARK_OVERRIDE_START="$2"
      shift 2
      ;;
    --watermark-override-tables)
      [[ $# -ge 2 ]] || usage_error "--watermark-override-tables requires a value" usage
      WATERMARK_OVERRIDE_TABLES="$2"
      shift 2
      ;;
    --reset-pipeline-state)
      RESET_PIPELINE_STATE=true
      shift
      ;;
    --single-run-bootstrap)
      RUN_SINGLE_BOOTSTRAP=true
      shift
      ;;
    --allow-future-watermark)
      ALLOW_FUTURE_WATERMARK=true
      shift
      ;;
    --firewall)
      RUN_FIREWALL=true
      shift
      ;;
    --from-stage)
      [[ $# -ge 2 ]] || usage_error "--from-stage requires a value" usage
      FROM_STAGE="$2"
      shift 2
      ;;
    --to-stage)
      [[ $# -ge 2 ]] || usage_error "--to-stage requires a value" usage
      TO_STAGE="$2"
      shift 2
      ;;
    --skip-stage)
      [[ $# -ge 2 ]] || usage_error "--skip-stage requires a value" usage
      SKIP_STAGES+=("$2")
      shift 2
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

if [[ "$RUN_SINGLE_BOOTSTRAP" == true ]]; then
  [[ -n "$WATERMARK_OVERRIDE_START" ]] || die "--single-run-bootstrap requires --watermark-override-start"
  [[ -n "$WATERMARK_OVERRIDE_TABLES" ]] || die "--single-run-bootstrap requires --watermark-override-tables"
fi

if [[ -n "$END_DATE" && -z "$START_DATE" ]]; then
  die "--end-date requires --start-date"
fi

[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE"

SIMULATE_DAY="${SIMULATE_DAY:-$RUN_DATE}"
START_DATE="${START_DATE:-$RUN_DATE}"
END_DATE="${END_DATE:-$START_DATE}"
[[ "$RESET_PIPELINE_STATE" == true || "$RESET_PIPELINE_STATE" == false ]] || die "--reset-pipeline-state must resolve to true or false"

require_cmd docker
require_cmd curl
require_cmd make
require_cmd tee
require_cmd python

mkdir -p "$ARTIFACT_DIR"
LOG_FILE="$ARTIFACT_DIR/run_testing_plan_all.log"
exec > >(tee "$LOG_FILE") 2>&1

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

API_BASE_URL="${API_BASE_URL:-http://localhost:8000}"
API_KEY="${API_KEY:-local-dev-api-key}"
PROMETHEUS_URL="${PROMETHEUS_URL:-http://localhost:9090}"
OTEL_METRICS_URL="${OTEL_METRICS_URL:-http://localhost:9464/metrics}"
GRAFANA_URL="${GRAFANA_URL:-http://localhost:3000}"
GRAFANA_ADMIN_USER="${GRAFANA_ADMIN_USER:-admin}"
GRAFANA_ADMIN_PASSWORD="${GRAFANA_ADMIN_PASSWORD:-admin}"
OBSERVABILITY_SERVICE_NAME="${OBSERVABILITY_SERVICE_NAME:-${SERVICE_NAME:-${PROJECT_SERVICE_NAME:-backend-data-platform-api}}}"

BASE_COMPOSE=(docker compose --env-file "$ENV_FILE" -f docker-compose.yaml)
TOOLING_COMPOSE=(docker compose --env-file "$ENV_FILE" -f docker-compose.yaml -f docker-compose.tools.yaml -f docker-compose.tools.dev.yaml --profile dev)
OBSERVABILITY_COMPOSE=(docker compose --env-file "$ENV_FILE" -f docker-compose.yaml -f docker-compose.observability.yaml -f docker-compose.tools.yaml -f docker-compose.tools.dev.yaml --profile dev)

BASE_STACK_STARTED=false
TOOLING_STACK_STARTED=false
OBSERVABILITY_STACK_STARTED=false
FIREWALL_APPLIED=false
FIREWALL_PRIVILEGE_CMD=()

STAGE_STATUS_DIR="$ARTIFACT_DIR/stage-status"
mkdir -p "$STAGE_STATUS_DIR"

STAGE_SEQUENCE=(
  baseline
  seed
  simulate-day
  historical-backfill-reset
  historical-backfill
  dbt-range-local-prep
  dbt-range-local
  observability
  ordered-tests
  failure-drills
  firewall
  single-run-bootstrap
)

stage_enabled() {
  local stage="$1"
  case "$stage" in
    baseline|seed|simulate-day|historical-backfill-reset|historical-backfill|dbt-range-local-prep|dbt-range-local|observability|ordered-tests|failure-drills)
      return 0
      ;;
    firewall)
      [[ "$RUN_FIREWALL" == true ]]
      ;;
    single-run-bootstrap)
      [[ "$RUN_SINGLE_BOOTSTRAP" == true ]]
      ;;
    *)
      die "Unknown stage: $stage"
      ;;
  esac
}

validate_stage_name() {
  local requested="$1"
  local stage
  for stage in "${STAGE_SEQUENCE[@]}"; do
    if [[ "$stage" == "$requested" ]]; then
      return 0
    fi
  done
  die "unknown stage name: $requested"
}

stage_index() {
  local requested="$1"
  local idx
  for idx in "${!STAGE_SEQUENCE[@]}"; do
    if [[ "${STAGE_SEQUENCE[$idx]}" == "$requested" ]]; then
      printf '%s\n' "$idx"
      return 0
    fi
  done
  return 1
}

stage_should_skip_by_name() {
  local requested="$1"
  local skipped
  for skipped in "${SKIP_STAGES[@]}"; do
    if [[ "$skipped" == "$requested" ]]; then
      return 0
    fi
  done
  return 1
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

should_run_stage() {
  local stage="$1"
  local idx from_idx to_idx

  validate_stage_name "$stage"
  idx="$(stage_index "$stage")"
  from_idx=0
  to_idx=$((${#STAGE_SEQUENCE[@]} - 1))

  if [[ -n "$FROM_STAGE" ]]; then
    from_idx="$(stage_index "$FROM_STAGE")"
  fi
  if [[ -n "$TO_STAGE" ]]; then
    to_idx="$(stage_index "$TO_STAGE")"
  fi
  if (( from_idx > to_idx )); then
    die "--from-stage must not come after --to-stage"
  fi

  if (( idx < from_idx || idx > to_idx )); then
    write_stage_status "$stage" skipped "outside requested stage range"
    append_stage_summary "$stage" skipped-range
    return 1
  fi

  if ! stage_enabled "$stage"; then
    write_stage_status "$stage" skipped "optional stage not requested"
    append_stage_summary "$stage" skipped-disabled
    return 1
  fi

  if stage_should_skip_by_name "$stage"; then
    write_stage_status "$stage" skipped "explicitly skipped via --skip-stage"
    append_stage_summary "$stage" skipped-flag
    return 1
  fi

  return 0
}

cleanup() {
  local exit_code="$1"
  if [[ "$SKIP_CLEANUP" == true ]]; then
    step_log "Skipping cleanup because --skip-cleanup was set"
    return
  fi

  if [[ "$OBSERVABILITY_STACK_STARTED" == true ]]; then
    step_log "Cleaning up observability/tooling overlay"
    "${OBSERVABILITY_COMPOSE[@]}" down -v --remove-orphans || log_warn "observability/tooling cleanup failed"
  elif [[ "$TOOLING_STACK_STARTED" == true ]]; then
    step_log "Cleaning up tooling overlay"
    "${TOOLING_COMPOSE[@]}" down -v --remove-orphans || log_warn "tooling cleanup failed"
  fi

  if [[ "$BASE_STACK_STARTED" == true ]]; then
    step_log "Cleaning up base stack"
    "${BASE_COMPOSE[@]}" down -v --remove-orphans || log_warn "base stack cleanup failed"
  fi

  if [[ "$FIREWALL_APPLIED" == true ]]; then
    step_log "Rolling back firewall policy"
    firewall_privileged_run rollback "$ARTIFACT_DIR/firewall_cleanup_rollback.txt" || log_warn "firewall rollback failed"
  fi

  return "$exit_code"
}

trap 'exit_code=$?; cleanup "$exit_code"; exit "$exit_code"' EXIT

capture_base_logs() {
  local prefix="$1"
  run "${BASE_COMPOSE[@]}" logs --timestamps init api db redis > "$ARTIFACT_DIR/${prefix}_compose_logs.txt"
}

run_api_check() {
  local name="$1"
  local url="$2"
  shift 2
  local artifact="$ARTIFACT_DIR/${name}.txt"
  local status_file="$ARTIFACT_DIR/${name}.http_code"
  local curl_exit=0

  step_log "Running API check ${name}: ${url}"
  curl --silent --show-error --location --write-out '%{http_code}' --output "$artifact" "$@" "$url" > "$status_file"
  curl_exit=$?
  if [[ "$curl_exit" -ne 0 ]]; then
    log_error "API check ${name} failed with curl exit ${curl_exit}; see ${artifact}"
    return "$curl_exit"
  fi

  local status
  status="$(<"$status_file")"
  printf 'HTTP %s\n' "$status" >> "$artifact"
  if [[ "$status" =~ ^2[0-9][0-9]$ ]]; then
    return 0
  fi
  log_error "API check ${name} returned unexpected HTTP status ${status}; see ${artifact}"
  return 1
}

run_api_check_with_retries() {
  local name="$1"
  local url="$2"
  local attempts="$3"
  local sleep_seconds="$4"
  shift 4
  local attempt=1

  while true; do
    if run_api_check "$name" "$url" "$@"; then
      return 0
    fi
    if (( attempt >= attempts )); then
      log_error "API check ${name} failed after ${attempts} attempts"
      return 1
    fi
    step_log "Retrying API check ${name} (${attempt}/${attempts}) after ${sleep_seconds}s"
    run sleep "$sleep_seconds"
    attempt=$((attempt + 1))
  done
}

run_api_checks() {
  step_log "Running isolated API checks against ${API_BASE_URL}"
  local failures=0
  if ! run_api_check_with_retries api_health "${API_BASE_URL}/health" 20 1; then
    failures=$((failures + 1))
  fi
  if ! run_api_check_with_retries api_ready "${API_BASE_URL}/ready" 20 1; then
    failures=$((failures + 1))
  fi
  if ! run_api_check_with_retries api_protected_ping "${API_BASE_URL}/api/v1/protected/ping" 20 1 -H "X-API-Key: ${API_KEY}"; then
    failures=$((failures + 1))
  fi
  if (( failures > 0 )); then
    log_error "API checks failed: ${failures} endpoint(s)"
    return 1
  fi
}

run_make_target() {
  local target="$1"
  shift || true
  run make "ENV_FILE=$ENV_FILE" "$target" "$@"
}

run_historical_backfill_reset_stage() {
  local reset_args=("START_DATE=$START_DATE" "END_DATE=$END_DATE")

  step_log "Running destructive bounded reset before replay for UTC window ${START_DATE}..${END_DATE}"
  printf "stage=historical-backfill-reset
run_date=%s
start_date=%s
end_date=%s
reset_pipeline_state=%s
" "$RUN_DATE" "$START_DATE" "$END_DATE" "$RESET_PIPELINE_STATE" > "$ARTIFACT_DIR/historical_backfill_reset_context.txt"
  if [[ "$RESET_PIPELINE_STATE" == true ]]; then
    reset_args+=("RESET_PIPELINE_STATE=true")
  fi
  run_make_target nightly-backfill-reset "${reset_args[@]}"
}

run_historical_backfill_flow() {
  local backfill_args=()

  step_log "Ensuring dbt tooling services are running for historical backfill and downstream dbt steps"
  run "${TOOLING_COMPOSE[@]}" up -d --remove-orphans db dbt
  TOOLING_STACK_STARTED=true

  backfill_args+=("START_DATE=$START_DATE" "END_DATE=$END_DATE")
  if [[ -n "$WATERMARK_OVERRIDE_START" ]]; then
    [[ -n "$WATERMARK_OVERRIDE_TABLES" ]] || die "--watermark-override-start requires --watermark-override-tables for historical backfill overrides"
    backfill_args+=("WATERMARK_OVERRIDE_START=$WATERMARK_OVERRIDE_START" "WATERMARK_OVERRIDE_TABLES=$WATERMARK_OVERRIDE_TABLES")
  fi

  step_log "Running historical backfill replay for UTC window ${START_DATE}..${END_DATE} with downstream dbt-run and dbt-test"
  printf "stage=historical-backfill
run_date=%s
start_date=%s
end_date=%s
watermark_override_start=%s
watermark_override_tables=%s
" "$RUN_DATE" "$START_DATE" "$END_DATE" "$WATERMARK_OVERRIDE_START" "$WATERMARK_OVERRIDE_TABLES" > "$ARTIFACT_DIR/historical_backfill_context.txt"
  run_make_target nightly-backfill "${backfill_args[@]}"
  run_make_target dbt-run
  run_make_target dbt-test
}

assert_local_range_pipeline_runs_ready() {
  local success_count
  success_count="$("${TOOLING_COMPOSE[@]}" exec -T db psql -U "${POSTGRES_USER:-postgres}" -d "${PROJECT_DATABASE_NAME:-northwind}" -Atc "select count(*) from raw.pipeline_runs where status = 'SUCCESS' and run_date between date '${START_DATE}' and date '${END_DATE}'")"
  if [[ "${success_count:-0}" -lt 1 ]]; then
    die "[dbt-range-local-prep][error] no SUCCESS raw.pipeline_runs rows found in [${START_DATE}, ${END_DATE}]. Run nightly backfill for this window before range dbt."
  fi
  step_log "dbt-range-local-prep validation passed: SUCCESS pipeline_runs rows in window=${success_count}"
}

run_dbt_range_local_prep_stage() {
  local backfill_args=()

  step_log "Preparing deterministic local range dbt window ${START_DATE}..${END_DATE}"
  run "${TOOLING_COMPOSE[@]}" up -d --remove-orphans db dbt
  TOOLING_STACK_STARTED=true

  # Ensure baseline remains deterministic even when resuming from this stage directly.
  run_make_target seed

  backfill_args+=("START_DATE=$START_DATE" "END_DATE=$END_DATE")
  if [[ -n "$WATERMARK_OVERRIDE_START" ]]; then
    [[ -n "$WATERMARK_OVERRIDE_TABLES" ]] || die "--watermark-override-start requires --watermark-override-tables for historical backfill overrides"
    backfill_args+=("WATERMARK_OVERRIDE_START=$WATERMARK_OVERRIDE_START" "WATERMARK_OVERRIDE_TABLES=$WATERMARK_OVERRIDE_TABLES")
  fi
  run_make_target nightly-backfill "${backfill_args[@]}"
  assert_local_range_pipeline_runs_ready

  printf "stage=dbt-range-local-prep
range_start_date=%s
range_end_date=%s
" "$START_DATE" "$END_DATE" > "$ARTIFACT_DIR/dbt_range_local_prep_context.txt"
}

run_dbt_range_local_stage() {
  step_log "Running local dbt range verification for UTC window ${START_DATE}..${END_DATE} (sequential run -> test)"
  run make "ENV_FILE=$ENV_FILE" "DBT_RUN_SELECTION_MODE=range" "DBT_RANGE_START_DATE=$START_DATE" "DBT_RANGE_END_DATE=$END_DATE" dbt-run
  run make "ENV_FILE=$ENV_FILE" "DBT_RUN_SELECTION_MODE=range" "DBT_RANGE_START_DATE=$START_DATE" "DBT_RANGE_END_DATE=$END_DATE" dbt-test
}

run_single_bootstrap_flow() {
  local run_date
  run_date="${SIMULATE_DAY:-${START_DATE:-$(date -u +%F)}}"

  step_log "Running single-run bootstrap flow for RUN_DATE=${run_date}"
  run env \
    RUN_DATE="$run_date" \
    WATERMARK_OVERRIDE_START="$WATERMARK_OVERRIDE_START" \
    WATERMARK_OVERRIDE_TABLES="$WATERMARK_OVERRIDE_TABLES" \
    ALLOW_FUTURE_WATERMARK_OVERRIDE="$([[ "$ALLOW_FUTURE_WATERMARK" == true ]] && printf true || printf false)" \
    make "ENV_FILE=$ENV_FILE" dbt-bootstrap
  run env \
    RUN_DATE="$run_date" \
    WATERMARK_OVERRIDE_START="$WATERMARK_OVERRIDE_START" \
    WATERMARK_OVERRIDE_TABLES="$WATERMARK_OVERRIDE_TABLES" \
    ALLOW_FUTURE_WATERMARK_OVERRIDE="$([[ "$ALLOW_FUTURE_WATERMARK" == true ]] && printf true || printf false)" \
    make "ENV_FILE=$ENV_FILE" dbt-run
  run env \
    RUN_DATE="$run_date" \
    WATERMARK_OVERRIDE_START="$WATERMARK_OVERRIDE_START" \
    WATERMARK_OVERRIDE_TABLES="$WATERMARK_OVERRIDE_TABLES" \
    ALLOW_FUTURE_WATERMARK_OVERRIDE="$([[ "$ALLOW_FUTURE_WATERMARK" == true ]] && printf true || printf false)" \
    make "ENV_FILE=$ENV_FILE" dbt-test
}

assert_firewall_prereqs() {
  require_cmd sudo
  require_cmd python3
  require_cmd iptables
  require_cmd ss
  if ! sudo -n true >/dev/null 2>&1; then
    die "--firewall requires passwordless sudo or a pre-authenticated sudo session"
  fi
}

configure_firewall_privilege() {
  FIREWALL_PRIVILEGE_CMD=(sudo -E)
}

firewall_privileged_run() {
  local action="$1"
  local artifact="$2"
  shift 2 || true
  run env FIREWALL_SCOPE=api-only "${FIREWALL_PRIVILEGE_CMD[@]}" scripts/security/apply_firewall_policy.sh "$action" "$@" | tee "$artifact"
}

run_firewall_phase() {
  step_log "Running firewall phase"
  assert_firewall_prereqs
  configure_firewall_privilege
  run scripts/security/apply_firewall_policy.sh print | tee "$ARTIFACT_DIR/firewall_print.txt"
  firewall_privileged_run apply "$ARTIFACT_DIR/firewall_apply.txt"
  FIREWALL_APPLIED=true
  run scripts/network/verify_api_ingress_policy.sh | tee "$ARTIFACT_DIR/firewall_verify.txt"
  firewall_privileged_run rollback "$ARTIFACT_DIR/firewall_rollback.txt"
  FIREWALL_APPLIED=false
}

assert_observability_prereqs() {
  require_cmd python
  [[ -n "${GRAFANA_URL// }" ]] || die "GRAFANA_URL is required for observability phase"
  [[ -n "${GRAFANA_ADMIN_USER// }" ]] || die "GRAFANA_ADMIN_USER is required for observability phase"
  [[ -n "${GRAFANA_ADMIN_PASSWORD// }" ]] || die "GRAFANA_ADMIN_PASSWORD is required for observability phase"
}

capture_http_sample() {
  local url="$1"
  local artifact="$2"
  curl --silent --show-error --location "$url" > "$artifact"
}

capture_nonempty_http_sample_with_retries() {
  local name="$1"
  local url="$2"
  local artifact="$3"
  local attempts="$4"
  local sleep_seconds="$5"
  local attempt=1

  while true; do
    if capture_http_sample "$url" "$artifact"; then
      if [[ -s "$artifact" ]]; then
        return 0
      fi
      log_warn "${name} returned empty body on attempt ${attempt}/${attempts}"
    else
      local curl_exit=$?
      log_warn "${name} request failed on attempt ${attempt}/${attempts} (curl exit ${curl_exit})"
    fi

    if (( attempt >= attempts )); then
      log_error "${name} did not return a non-empty response after ${attempts} attempts"
      return 1
    fi

    run sleep "$sleep_seconds" || return $?
    attempt=$((attempt + 1))
  done
}

run_grafana_smoke_with_retries() {
  local attempts="$1"
  local sleep_seconds="$2"
  local attempt=1

  while true; do
    if env \
      GRAFANA_ADMIN_USER="$GRAFANA_ADMIN_USER" \
      GRAFANA_ADMIN_PASSWORD="$GRAFANA_ADMIN_PASSWORD" \
      python3 scripts/ops/verify_grafana_dashboards_smoke.py \
        --grafana-url "$GRAFANA_URL" \
        --artifact-dir "$ARTIFACT_DIR/grafana-smoke" \
        --service-name "$OBSERVABILITY_SERVICE_NAME"; then
      return 0
    fi

    if (( attempt >= attempts )); then
      log_error "Grafana smoke failed after ${attempts} attempts"
      return 1
    fi

    step_log "Retrying Grafana smoke (${attempt}/${attempts}) after ${sleep_seconds}s"
    run sleep "$sleep_seconds" || return $?
    attempt=$((attempt + 1))
  done
}

prometheus_query() {
  local name="$1"
  local query="$2"
  local artifact="$ARTIFACT_DIR/${name}.json"

  step_log "Running Prometheus query ${name}: ${query}"
  curl --silent --show-error --get "${PROMETHEUS_URL}/api/v1/query" --data-urlencode "query=${query}" > "$artifact"
  python - "$artifact" "$name" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
name = sys.argv[2]
try:
    payload = json.loads(path.read_text())
except json.JSONDecodeError as exc:
    raise SystemExit(f"[{name}] invalid JSON: {exc}")
status = payload.get("status")
if status != "success":
    raise SystemExit(f"[{name}] Prometheus query status={status!r}")
if "data" not in payload:
    raise SystemExit(f"[{name}] Prometheus response missing data field")
PY
}

run_observability_phase() {
  step_log "Running observability phase"
  assert_observability_prereqs
  if ! run "${OBSERVABILITY_COMPOSE[@]}" up --build -d --remove-orphans; then
    return 1
  fi
  OBSERVABILITY_STACK_STARTED=true
  if ! run "${OBSERVABILITY_COMPOSE[@]}" ps | tee "$ARTIFACT_DIR/observability_compose_ps.txt"; then
    return 1
  fi

  if ! run_api_check_with_retries prometheus_ready "${PROMETHEUS_URL}/-/ready" 20 1; then
    return 1
  fi
  if ! run "${OBSERVABILITY_COMPOSE[@]}" exec api /bin/sh -lc 'env | grep ^OTEL_EXPORTER_OTLP' | tee "$ARTIFACT_DIR/api_otel_env.txt"; then
    return 1
  fi

  if ! run_api_checks; then
    return 1
  fi
  if ! run python3 scripts/ops/verify_trace_pipeline_smoke.py \
    --prometheus-url "$PROMETHEUS_URL" \
    --api-base-url "$API_BASE_URL" \
    --api-key "$API_KEY" \
    --artifact-dir "$ARTIFACT_DIR/trace-smoke" \
    --service-name "$OBSERVABILITY_SERVICE_NAME" \
    --route /api/v1/protected/ping; then
    return 1
  fi
  if ! capture_nonempty_http_sample_with_retries "OTEL metrics endpoint" "$OTEL_METRICS_URL" "$ARTIFACT_DIR/otel_metrics.txt" 20 1; then
    return 1
  fi
  if ! python - "$ARTIFACT_DIR/otel_metrics.txt" <<'PY'
import sys
from pathlib import Path
path = Path(sys.argv[1])
lines = path.read_text().splitlines()
Path(f"{path}.head").write_text("\n".join(lines[:20]) + ("\n" if lines else ""))
if not lines:
    raise SystemExit("OTEL metrics endpoint returned no content")
PY
  then
    return 1
  fi
  if ! prometheus_query prometheus_up_exporters 'up{job=~"prometheus|node_exporter|postgres_exporter|redis_exporter|statsd_exporter"}'; then
    return 1
  fi
  if ! prometheus_query prometheus_scrape_exporters 'scrape_duration_seconds{job=~"prometheus|node_exporter|postgres_exporter|redis_exporter|statsd_exporter"}'; then
    return 1
  fi
  if ! prometheus_query prometheus_up_otel_collector 'up{job="otel_collector"}'; then
    return 1
  fi
  if ! prometheus_query prometheus_scrape_otel_collector 'scrape_duration_seconds{job="otel_collector"}'; then
    return 1
  fi
  if ! run_grafana_smoke_with_retries 10 2; then
    return 1
  fi
  if ! run sleep 10; then
    return 1
  fi

  if ! prometheus_query http_server_duration_count 'http_server_duration_milliseconds_count{service_name="northwind-data-platform-api"}'; then
    return 1
  fi
  if ! prometheus_query http_server_duration_sum 'http_server_duration_milliseconds_sum{service_name="northwind-data-platform-api"}'; then
    return 1
  fi
  if ! prometheus_query http_server_duration_bucket 'http_server_duration_milliseconds_bucket{service_name="northwind-data-platform-api"}'; then
    return 1
  fi
  if ! run "${OBSERVABILITY_COMPOSE[@]}" logs prometheus --tail=200 > "$ARTIFACT_DIR/observability_prometheus_logs.txt"; then
    return 1
  fi
}

assert_ordered_tests_prereqs() {
  require_cmd pytest
}

assert_failure_drills_prereqs() {
  [[ -x ./scripts/ops/run_failure_drills.sh ]] || die "failure drill script is not executable"
}

execute_stage() {
  local stage="$1"
  local exit_code=0
  shift
  if ! should_run_stage "$stage"; then
    step_log "Skipping stage: $stage"
    return 0
  fi

  write_stage_status "$stage" running
  append_stage_summary "$stage" running
  step_log "Starting stage: $stage"
  if "$@"; then
    exit_code=0
  else
    exit_code=$?
  fi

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

for stage_name in "${SKIP_STAGES[@]}"; do
  validate_stage_name "$stage_name"
done
[[ -z "$FROM_STAGE" ]] || validate_stage_name "$FROM_STAGE"
[[ -z "$TO_STAGE" ]] || validate_stage_name "$TO_STAGE"
if [[ -n "$FROM_STAGE" && -n "$TO_STAGE" ]]; then
  if (( $(stage_index "$FROM_STAGE") > $(stage_index "$TO_STAGE") )); then
    die "--from-stage must not come after --to-stage"
  fi
fi

if [[ "$RUN_FIREWALL" == true ]]; then
  assert_firewall_prereqs
fi
assert_observability_prereqs
assert_ordered_tests_prereqs
assert_failure_drills_prereqs

step_log "Artifact directory: $ARTIFACT_DIR"
step_log "Using env file: $ENV_FILE"
step_log "Canonical UTC run date: $RUN_DATE"
step_log "simulate-day date: $SIMULATE_DAY"
step_log "Replay/reset window: $START_DATE..$END_DATE"
step_log "Destructive reset scope: raw nightly partitions for UTC window $START_DATE..$END_DATE"
printf "run_date=%s
simulate_day=%s
reset_window_start=%s
reset_window_end=%s
reset_pipeline_state=%s
" "$RUN_DATE" "$SIMULATE_DAY" "$START_DATE" "$END_DATE" "$RESET_PIPELINE_STATE" > "$ARTIFACT_DIR/run_context.txt"

run_baseline_stage() {
  step_log "Baseline phase: preflight and base stack startup"
  run_make_target preflight-local
  run "${BASE_COMPOSE[@]}" up --build -d --wait --remove-orphans
  BASE_STACK_STARTED=true
  run "${BASE_COMPOSE[@]}" ps | tee "$ARTIFACT_DIR/base_compose_ps.txt"
  capture_base_logs baseline
  run_api_checks
}

run_seed_stage() {
  step_log "Running seed step"
  run_make_target seed
}

run_simulate_day_stage() {
  step_log "Running simulate-day for UTC date ${SIMULATE_DAY}"
  run_make_target simulate-day "RUN_DATE=$SIMULATE_DAY"
}

run_ordered_tests_stage() {
  local ordered_tests_artifact_dir
  local ordered_tests_status_file
  local ordered_tests_status

  step_log "Running ordered test execution"

  # Reduce cross-stage resource pressure before the longest host-level test phase.
  if [[ "$OBSERVABILITY_STACK_STARTED" == true ]]; then
    step_log "Stopping observability/tooling overlay before ordered-tests to keep execution deterministic"
    run "${OBSERVABILITY_COMPOSE[@]}" down --remove-orphans
    OBSERVABILITY_STACK_STARTED=false
    TOOLING_STACK_STARTED=false
    BASE_STACK_STARTED=false
    run "${BASE_COMPOSE[@]}" up -d --wait db redis
    BASE_STACK_STARTED=true
  fi

  ordered_tests_artifact_dir="$ARTIFACT_DIR/ordered-tests"
  ordered_tests_status_file="$ordered_tests_artifact_dir/status.env"
  mkdir -p "$ordered_tests_artifact_dir"

  run env ORDERED_TESTS_ARTIFACT_DIR="$ordered_tests_artifact_dir" make "ENV_FILE=$ENV_FILE" ordered-test-execution

  [[ -f "$ordered_tests_status_file" ]] || die "ordered-tests status file missing: $ordered_tests_status_file"
  ordered_tests_status="$(awk -F= '$1=="status"{print $2}' "$ordered_tests_status_file" | tail -n1)"
  [[ "$ordered_tests_status" == "completed" ]] || die "ordered-tests did not report completed status (status=${ordered_tests_status:-unknown}). See $ordered_tests_status_file"
}

run_failure_drills_stage() {
  step_log "Running failure drills"
  run ./scripts/ops/run_failure_drills.sh --env-file "$ENV_FILE" --compose-file docker-compose.yaml --artifact-dir "$ARTIFACT_DIR/failure-drills"
}

execute_stage baseline run_baseline_stage
execute_stage seed run_seed_stage
execute_stage simulate-day run_simulate_day_stage
execute_stage historical-backfill-reset run_historical_backfill_reset_stage
execute_stage historical-backfill run_historical_backfill_flow
execute_stage dbt-range-local-prep run_dbt_range_local_prep_stage
execute_stage dbt-range-local run_dbt_range_local_stage
execute_stage observability run_observability_phase
execute_stage ordered-tests run_ordered_tests_stage
execute_stage failure-drills run_failure_drills_stage
execute_stage firewall run_firewall_phase
execute_stage single-run-bootstrap run_single_bootstrap_flow

step_log "Testing plan workflow completed"
