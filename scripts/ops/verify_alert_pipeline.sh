#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

usage() {
  cat <<'USAGE'
Usage: verify_alert_pipeline.sh --alertmanager-url URL --expected-receivers r1,r2 [options]

Required:
  --alertmanager-url URL         Base Alertmanager URL (e.g., https://alertmanager.example.com)
  --expected-receivers LIST      Comma-separated receiver names expected for the test alert route

Optional:
  --alert-name NAME             Alert label: alertname (default: MetricsAlertPipelineSmoke)
  --summary TEXT                Alert annotation summary (default: Metrics alert pipeline smoke test)
  --description TEXT            Alert annotation description (default: Automated alert route verification for deployment pipeline.)
  --service NAME                 Alert label: service (default: cd-deploy-smoke)
  --team NAME                    Alert label: team (default: sre)
  --severity LEVEL               Alert label: severity (default: page)
  --timeout-seconds N            Poll timeout for route verification (default: 60)
  --poll-interval-seconds N      Poll interval (default: 5)
  --artifact-dir DIR             Directory for smoke-check artifacts (default: alert-smoke-artifacts)
  --skip-trigger                 Skip POSTing a test alert and verify endpoint only
  -h, --help                     Show this help text
USAGE
}


ALERTMANAGER_URL=""
EXPECTED_RECEIVERS=""
ALERT_NAME="MetricsAlertPipelineSmoke"
ALERT_SUMMARY="Metrics alert pipeline smoke test"
ALERT_DESCRIPTION="Automated alert route verification for deployment pipeline."
SERVICE="cd-deploy-smoke"
TEAM="sre"
SEVERITY="page"
TIMEOUT_SECONDS=60
POLL_INTERVAL_SECONDS=5
ARTIFACT_DIR="alert-smoke-artifacts"
SKIP_TRIGGER="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --alertmanager-url)
      ALERTMANAGER_URL="${2:-}"
      shift 2
      ;;
    --expected-receivers)
      EXPECTED_RECEIVERS="${2:-}"
      shift 2
      ;;
    --alert-name)
      ALERT_NAME="${2:-}"
      shift 2
      ;;
    --summary)
      ALERT_SUMMARY="${2:-}"
      shift 2
      ;;
    --description)
      ALERT_DESCRIPTION="${2:-}"
      shift 2
      ;;
    --service)
      SERVICE="${2:-}"
      shift 2
      ;;
    --team)
      TEAM="${2:-}"
      shift 2
      ;;
    --severity)
      SEVERITY="${2:-}"
      shift 2
      ;;
    --timeout-seconds)
      TIMEOUT_SECONDS="${2:-}"
      shift 2
      ;;
    --poll-interval-seconds)
      POLL_INTERVAL_SECONDS="${2:-}"
      shift 2
      ;;
    --artifact-dir)
      ARTIFACT_DIR="${2:-}"
      shift 2
      ;;
    --skip-trigger)
      SKIP_TRIGGER="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

if [[ -z "$ALERTMANAGER_URL" || -z "$EXPECTED_RECEIVERS" ]]; then
  echo "--alertmanager-url and --expected-receivers are required." >&2
  usage
  exit 1
fi

if ! [[ "$TIMEOUT_SECONDS" =~ ^[0-9]+$ ]] || ! [[ "$POLL_INTERVAL_SECONDS" =~ ^[0-9]+$ ]]; then
  echo "--timeout-seconds and --poll-interval-seconds must be integers." >&2
  exit 1
fi

require_cmd curl
require_cmd jq

mkdir -p "$ARTIFACT_DIR"
LOG_FILE="$ARTIFACT_DIR/verify_alert_pipeline.log"
REPORT_FILE="$ARTIFACT_DIR/verify_alert_pipeline_report.json"

exec > >(tee "$LOG_FILE") 2>&1

ts() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

ALERTMANAGER_URL="${ALERTMANAGER_URL%/}"
SMOKE_ID="cd-alert-smoke-$(date -u +%Y%m%dT%H%M%SZ)-$RANDOM"
START_EPOCH=$(date +%s)

echo "[$(ts)] Alert pipeline verification started"
echo "[$(ts)] Alertmanager URL: $ALERTMANAGER_URL"
echo "[$(ts)] Expected receivers: $EXPECTED_RECEIVERS"
echo "[$(ts)] Smoke ID: $SMOKE_ID"

status_code=$(curl --silent --show-error --max-time 15 --output /dev/null --write-out '%{http_code}' "$ALERTMANAGER_URL/-/ready")
if [[ "$status_code" != "200" ]]; then
  echo "[$(ts)] ERROR: Alertmanager readiness failed (HTTP $status_code)."
  jq -n --arg status "failed" --arg reason "readiness-check" --arg http_code "$status_code" '{status:$status, reason:$reason, http_code:$http_code}' > "$REPORT_FILE"
  exit 1
fi
echo "[$(ts)] Alertmanager readiness OK"

status_payload=$(curl --silent --show-error --max-time 15 "$ALERTMANAGER_URL/api/v2/status")
if [[ -z "$status_payload" ]]; then
  echo "[$(ts)] ERROR: Empty /api/v2/status response."
  jq -n --arg status "failed" --arg reason "empty-status-response" '{status:$status, reason:$reason}' > "$REPORT_FILE"
  exit 1
fi

echo "$status_payload" | jq . >/dev/null

echo "[$(ts)] Alertmanager status API reachable"

if [[ "$SKIP_TRIGGER" == "true" ]]; then
  echo "[$(ts)] Trigger skipped by --skip-trigger"
  jq -n \
    --arg status "passed" \
    --arg mode "endpoint-only" \
    --arg alertmanager_url "$ALERTMANAGER_URL" \
    --arg timestamp "$(ts)" \
    '{status:$status, mode:$mode, alertmanager_url:$alertmanager_url, verified_at:$timestamp}' > "$REPORT_FILE"
  echo "[$(ts)] Verification PASSED (endpoint-only)"
  exit 0
fi

starts_at=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
ends_at=$(date -u -d '+10 minutes' +"%Y-%m-%dT%H:%M:%SZ")

payload=$(jq -n \
  --arg alertname "$ALERT_NAME" \
  --arg service "$SERVICE" \
  --arg team "$TEAM" \
  --arg severity "$SEVERITY" \
  --arg summary "$ALERT_SUMMARY" \
  --arg description "$ALERT_DESCRIPTION" \
  --arg smoke_id "$SMOKE_ID" \
  --arg startsAt "$starts_at" \
  --arg endsAt "$ends_at" \
  '[{
    labels: {
      alertname: $alertname,
      service: $service,
      team: $team,
      severity: $severity,
      smoke_id: $smoke_id,
      source: "cd-verification"
    },
    annotations: {
      summary: $summary,
      description: $description
    },
    startsAt: $startsAt,
    endsAt: $endsAt
  }]')

echo "[$(ts)] Posting controlled test alert"
post_code=$(curl --silent --show-error --max-time 15 --output /dev/null --write-out '%{http_code}' \
  -H 'Content-Type: application/json' \
  -X POST \
  --data "$payload" \
  "$ALERTMANAGER_URL/api/v2/alerts")

if [[ "$post_code" != "200" ]]; then
  echo "[$(ts)] ERROR: Unable to post test alert (HTTP $post_code)."
  jq -n --arg status "failed" --arg reason "post-alert-failed" --arg http_code "$post_code" '{status:$status, reason:$reason, http_code:$http_code}' > "$REPORT_FILE"
  exit 1
fi

echo "[$(ts)] Test alert posted successfully"

IFS=',' read -r -a expected <<< "$EXPECTED_RECEIVERS"
for i in "${!expected[@]}"; do
  expected[$i]="$(echo "${expected[$i]}" | xargs)"
done
expected_sorted=$(printf '%s
' "${expected[@]}" | sed '/^$/d' | sort -u)

actual_sorted=""
deadline=$((START_EPOCH + TIMEOUT_SECONDS))
while [[ $(date +%s) -le $deadline ]]; do
  groups_json=$(curl --silent --show-error --max-time 15 "$ALERTMANAGER_URL/api/v2/alerts/groups")
  actual_sorted=$(echo "$groups_json" | jq -r --arg smoke_id "$SMOKE_ID" '
    [ .[]
      | select(any(.alerts[]?; .labels.smoke_id == $smoke_id))
      | .receiver.name
    ]
    | sort
    | unique
    | .[]?
  ')

  if [[ -n "$actual_sorted" ]]; then
    break
  fi

  sleep "$POLL_INTERVAL_SECONDS"
done

if [[ -z "$actual_sorted" ]]; then
  echo "[$(ts)] ERROR: Timed out waiting for alert grouping and receiver mapping."
  jq -n \
    --arg status "failed" \
    --arg reason "receiver-mapping-timeout" \
    --arg smoke_id "$SMOKE_ID" \
    --arg timeout_seconds "$TIMEOUT_SECONDS" \
    '{status:$status, reason:$reason, smoke_id:$smoke_id, timeout_seconds:($timeout_seconds|tonumber)}' > "$REPORT_FILE"
  exit 1
fi

missing=$(comm -23 <(printf '%s
' "$expected_sorted") <(printf '%s
' "$actual_sorted"))
unexpected=$(comm -13 <(printf '%s
' "$expected_sorted") <(printf '%s
' "$actual_sorted"))

if [[ -n "$missing" || -n "$unexpected" ]]; then
  echo "[$(ts)] ERROR: Receiver mapping mismatch"
  echo "[$(ts)] Missing receivers: ${missing:-none}"
  echo "[$(ts)] Unexpected receivers: ${unexpected:-none}"
  jq -n \
    --arg status "failed" \
    --arg reason "receiver-mismatch" \
    --arg smoke_id "$SMOKE_ID" \
    --arg expected_receivers "$expected_sorted" \
    --arg actual_receivers "$actual_sorted" \
    --arg missing_receivers "$missing" \
    --arg unexpected_receivers "$unexpected" \
    '{
      status:$status,
      reason:$reason,
      smoke_id:$smoke_id,
      expected_receivers: ($expected_receivers | split("\n") | map(select(length > 0))),
      actual_receivers: ($actual_receivers | split("\n") | map(select(length > 0))),
      missing_receivers: ($missing_receivers | split("\n") | map(select(length > 0))),
      unexpected_receivers: ($unexpected_receivers | split("\n") | map(select(length > 0)))
    }' > "$REPORT_FILE"
  exit 1
fi

echo "[$(ts)] Receiver mapping confirmed:"
printf '%s
' "$actual_sorted" | sed 's/^/  - /'

jq -n \
  --arg status "passed" \
  --arg smoke_id "$SMOKE_ID" \
  --arg alertmanager_url "$ALERTMANAGER_URL" \
  --arg alert_name "$ALERT_NAME" \
  --arg service "$SERVICE" \
  --arg team "$TEAM" \
  --arg severity "$SEVERITY" \
  --arg expected_receivers "$expected_sorted" \
  --arg actual_receivers "$actual_sorted" \
  --arg verified_at "$(ts)" \
  '{
    status:$status,
    smoke_id:$smoke_id,
    alertmanager_url:$alertmanager_url,
    alert_name:$alert_name,
    labels:{service:$service, team:$team, severity:$severity},
    expected_receivers: ($expected_receivers | split("\n") | map(select(length > 0))),
    actual_receivers: ($actual_receivers | split("\n") | map(select(length > 0))),
    verified_at:$verified_at
  }' > "$REPORT_FILE"

echo "[$(ts)] Verification PASSED"
echo "[$(ts)] Log file: $LOG_FILE"
echo "[$(ts)] Report file: $REPORT_FILE"
