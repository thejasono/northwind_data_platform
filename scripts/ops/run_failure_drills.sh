#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

usage() {
  cat <<'USAGE'
Usage: ./scripts/ops/run_failure_drills.sh [options]

Runs the Section 3.8 readiness failure drills with deterministic logging.

Options:
  --env-file PATH                Compose env file (default: .env.local)
  --compose-file PATH            Compose file (default: docker-compose.yaml)
  --artifact-dir DIR             Artifact directory (default: failure-drill-artifacts/<utc-ts>)
  --api-url URL                  API base URL (default: http://localhost:8000)
  --baseline-sleep-seconds N     Sleep after baseline startup (default: 15)
  --db-stop-probes N             Probe attempts while DB is stopped (default: 10)
  --db-recovery-probes N         Probe attempts while DB recovers (default: 30)
  --probe-interval-seconds N     Interval between probe attempts (default: 1)
  --downstream-timeout-seconds N Forced downstream timeout for drill 2 (default: 1)
  -h, --help                     Show this help text
USAGE
}

ENV_FILE=".env.local"
COMPOSE_FILE="docker-compose.yaml"
ARTIFACT_DIR="failure-drill-artifacts/$(date -u +%Y%m%dT%H%M%SZ)"
API_URL="http://localhost:8000"
BASELINE_SLEEP_SECONDS=15
DB_STOP_PROBES=10
DB_RECOVERY_PROBES=30
PROBE_INTERVAL_SECONDS=1
DOWNSTREAM_TIMEOUT_SECONDS=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      [[ $# -ge 2 ]] || usage_error "--env-file requires a value" usage
      ENV_FILE="$2"
      shift 2
      ;;
    --compose-file)
      [[ $# -ge 2 ]] || usage_error "--compose-file requires a value" usage
      COMPOSE_FILE="$2"
      shift 2
      ;;
    --artifact-dir)
      [[ $# -ge 2 ]] || usage_error "--artifact-dir requires a value" usage
      ARTIFACT_DIR="$2"
      shift 2
      ;;
    --api-url)
      [[ $# -ge 2 ]] || usage_error "--api-url requires a value" usage
      API_URL="$2"
      shift 2
      ;;
    --baseline-sleep-seconds)
      [[ $# -ge 2 ]] || usage_error "--baseline-sleep-seconds requires a value" usage
      BASELINE_SLEEP_SECONDS="$2"
      shift 2
      ;;
    --db-stop-probes)
      [[ $# -ge 2 ]] || usage_error "--db-stop-probes requires a value" usage
      DB_STOP_PROBES="$2"
      shift 2
      ;;
    --db-recovery-probes)
      [[ $# -ge 2 ]] || usage_error "--db-recovery-probes requires a value" usage
      DB_RECOVERY_PROBES="$2"
      shift 2
      ;;
    --probe-interval-seconds)
      [[ $# -ge 2 ]] || usage_error "--probe-interval-seconds requires a value" usage
      PROBE_INTERVAL_SECONDS="$2"
      shift 2
      ;;
    --downstream-timeout-seconds)
      [[ $# -ge 2 ]] || usage_error "--downstream-timeout-seconds requires a value" usage
      DOWNSTREAM_TIMEOUT_SECONDS="$2"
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

require_cmd docker
require_cmd curl
require_cmd python3

[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE"
[[ -f "$COMPOSE_FILE" ]] || die "compose file not found: $COMPOSE_FILE"

mkdir -p "$ARTIFACT_DIR"
LOG_FILE="$ARTIFACT_DIR/run_failure_drills.log"
SUMMARY_FILE="$ARTIFACT_DIR/summary.txt"
REPORT_FILE="$ARTIFACT_DIR/report.json"
DB_PROBES_FILE="$ARTIFACT_DIR/db_outage_probes.tsv"
DOWNSTREAM_PROBES_FILE="$ARTIFACT_DIR/downstream_timeout_probes.tsv"

exec > >(tee "$LOG_FILE") 2>&1

compose_cmd=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
ready_url="${API_URL%/}/ready"

run_cmd() {
  log_info "CMD: $*"
  "$@"
}

capture_compose_state() {
  local label="$1"
  run_cmd "${compose_cmd[@]}" ps > "$ARTIFACT_DIR/${label}_compose_ps.txt"
  run_cmd "${compose_cmd[@]}" logs --timestamps api db redis init --tail=200 > "$ARTIFACT_DIR/${label}_compose_logs.txt" || true
}

probe_ready() {
  local label="$1"
  local headers_file body_file http_code now cache_header expires_header
  headers_file="$ARTIFACT_DIR/${label}_headers.txt"
  body_file="$ARTIFACT_DIR/${label}_body.json"
  now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

  http_code=$(curl -sS -D "$headers_file" -o "$body_file" -w '%{http_code}' "$ready_url" || true)
  cache_header=$(awk -F': ' 'tolower($1)=="x-readiness-cache" {gsub("\r", "", $2); print $2}' "$headers_file" | tail -n1)
  expires_header=$(awk -F': ' 'tolower($1)=="x-readiness-expires-at" {gsub("\r", "", $2); print $2}' "$headers_file" | tail -n1)
  cache_header=${cache_header:-unknown}
  expires_header=${expires_header:-unknown}

  printf '[%s] /ready -> HTTP %s cache=%s expires_at=%s\n' "$now" "$http_code" "$cache_header" "$expires_header" >&2
  cat "$body_file" >&2
  printf '\n' >&2
  printf '%s\t%s\t%s\t%s\n' "$now" "$http_code" "$cache_header" "$expires_header"
}

append_probe() {
  local file="$1"
  shift
  printf '%s\n' "$*" >> "$file"
}

summarize_probe_file() {
  local file="$1"
  local recovery_after="${2:-}"
  local unhealthy_time recovery_time cache_hits
  unhealthy_time=$(awk -F'\t' '$2 == "503" {print $1; exit}' "$file")
  if [[ -n "$recovery_after" ]]; then
    recovery_time=$(awk -F'\t' -v recovery_after="$recovery_after" '$2 == "200" && $1 >= recovery_after {print $1; exit}' "$file")
  else
    recovery_time=$(awk -F'\t' '$2 == "200" {print $1; exit}' "$file")
  fi
  cache_hits=$(awk -F'\t' '$3 == "hit" {count++} END {print count+0}' "$file")
  printf '%s|%s|%s\n' "${unhealthy_time:-}" "${recovery_time:-}" "$cache_hits"
}

log_info "Failure drill artifact dir: $ARTIFACT_DIR"
log_info "Readiness target: $ready_url"
printf 'timestamp_utc\thttp_code\tx_readiness_cache\tx_readiness_expires_at\n' > "$DB_PROBES_FILE"
printf 'timestamp_utc\thttp_code\tx_readiness_cache\tx_readiness_expires_at\n' > "$DOWNSTREAM_PROBES_FILE"

log_info "Phase 1: baseline startup"
run_cmd "${compose_cmd[@]}" up --build -d
log_info "Sleeping ${BASELINE_SLEEP_SECONDS}s before baseline readiness check"
sleep "$BASELINE_SLEEP_SECONDS"
baseline_probe="$(probe_ready baseline)"
printf '%s\n' "$baseline_probe" | tail -n1 > "$ARTIFACT_DIR/baseline_probe.tsv"
capture_compose_state baseline

log_info "Phase 2: DB outage drill"
DB_STOP_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
run_cmd "${compose_cmd[@]}" stop db
for ((i=1; i<=DB_STOP_PROBES; i++)); do
  append_probe "$DB_PROBES_FILE" "$(probe_ready "db_stop_${i}" | tail -n1)"
  sleep "$PROBE_INTERVAL_SECONDS"
done
DB_START_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
run_cmd "${compose_cmd[@]}" start db
for ((i=1; i<=DB_RECOVERY_PROBES; i++)); do
  line="$(probe_ready "db_recovery_${i}" | tail -n1)"
  append_probe "$DB_PROBES_FILE" "$line"
  if [[ "$(printf '%s' "$line" | awk -F'\t' '{print $2}')" == "200" ]]; then
    break
  fi
  sleep "$PROBE_INTERVAL_SECONDS"
done
capture_compose_state db_outage

log_info "Phase 3: downstream-timeout drill"
run_cmd "${compose_cmd[@]}" down
run_cmd env \
  READINESS_DOWNSTREAM_ENDPOINTS='http://10.255.255.1:81/ready' \
  READINESS_DOWNSTREAM_TIMEOUT_SECONDS="$DOWNSTREAM_TIMEOUT_SECONDS" \
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" up --build -d --wait
sleep "$BASELINE_SLEEP_SECONDS"
append_probe "$DOWNSTREAM_PROBES_FILE" "$(probe_ready downstream_timeout | tail -n1)"
capture_compose_state downstream_timeout

log_info "Phase 4: downstream-timeout recovery drill"
DOWNSTREAM_RESTORE_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
run_cmd "${compose_cmd[@]}" down
run_cmd "${compose_cmd[@]}" up --build -d
sleep "$BASELINE_SLEEP_SECONDS"
for ((i=1; i<=DB_RECOVERY_PROBES; i++)); do
  line="$(probe_ready "downstream_recovery_${i}" | tail -n1)"
  append_probe "$DOWNSTREAM_PROBES_FILE" "$line"
  if [[ "$(printf '%s' "$line" | awk -F'\t' '{print $2}')" == "200" ]]; then
    break
  fi
  sleep "$PROBE_INTERVAL_SECONDS"
done
capture_compose_state downstream_recovery

IFS='|' read -r db_first_unhealthy db_first_recovery db_cache_hits <<< "$(summarize_probe_file "$DB_PROBES_FILE" "$DB_START_TIME")"
IFS='|' read -r downstream_first_unhealthy downstream_first_recovery downstream_cache_hits <<< "$(summarize_probe_file "$DOWNSTREAM_PROBES_FILE" "$DOWNSTREAM_RESTORE_TIME")"

cat > "$SUMMARY_FILE" <<SUMMARY
Failure drill summary
Artifact directory: $ARTIFACT_DIR

Baseline
- initial /ready probe recorded in: baseline_headers.txt + baseline_body.json

DB outage drill
- db stopped at: ${DB_STOP_TIME}
- first observed /ready=503 at: ${db_first_unhealthy:-not-observed}
- db started at: ${DB_START_TIME}
- first observed /ready=200 after db start at: ${db_first_recovery:-not-observed}
- readiness cache hits observed: ${db_cache_hits}

Downstream-timeout drill
- first observed /ready=503 at: ${downstream_first_unhealthy:-not-observed}
- baseline downstream config restored at: ${DOWNSTREAM_RESTORE_TIME}
- first observed /ready=200 after downstream restore at: ${downstream_first_recovery:-not-observed}
- readiness cache hits observed: ${downstream_cache_hits}

Interpretation
- Docker compose service health reflects /health liveness, not /ready traffic readiness.
- X-Readiness-Cache=hit means the response came from the API readiness cache during READINESS_CACHE_TTL_SECONDS.
SUMMARY

python3 - <<PY > "$REPORT_FILE"
import json

summary = {
    "artifact_dir": ${ARTIFACT_DIR@Q},
    "db_outage": {
        "stopped_at": ${DB_STOP_TIME@Q},
        "started_at": ${DB_START_TIME@Q},
        "first_unhealthy_at": ${db_first_unhealthy@Q},
        "first_recovery_at": ${db_first_recovery@Q},
        "cache_hits": int(${db_cache_hits@Q}),
    },
    "downstream_timeout": {
        "first_unhealthy_at": ${downstream_first_unhealthy@Q},
        "restore_started_at": ${DOWNSTREAM_RESTORE_TIME@Q},
        "first_recovery_at": ${downstream_first_recovery@Q},
        "cache_hits": int(${downstream_cache_hits@Q}),
    },
}
print(json.dumps(summary, indent=2))
PY

cat "$SUMMARY_FILE"
log_info "Failure drills complete"
