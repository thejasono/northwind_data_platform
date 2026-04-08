#!/usr/bin/env bash
set -euo pipefail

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

LOG_DIR="${LOG_DIR:-logs}"
TIMESTAMP="$(date +%F-%H%M%S)"
LOG_PATH="${LOG_DIR}/test-run-${TIMESTAMP}.log"
ORDERED_TESTS_ARTIFACT_DIR="${ORDERED_TESTS_ARTIFACT_DIR:-}"
ORDERED_TESTS_STATUS_FILE=""
ORDERED_TESTS_STAGE_SUMMARY_FILE=""

mkdir -p "$LOG_DIR"

# Optional status artifacts consumed by the local testing-plan wrapper.
if [[ -n "${ORDERED_TESTS_ARTIFACT_DIR// }" ]]; then
    mkdir -p "$ORDERED_TESTS_ARTIFACT_DIR"
    ORDERED_TESTS_STATUS_FILE="${ORDERED_TESTS_ARTIFACT_DIR}/status.env"
    ORDERED_TESTS_STAGE_SUMMARY_FILE="${ORDERED_TESTS_ARTIFACT_DIR}/stage-summary.log"
fi

write_status() {
    local status="$1"
    local note="${2:-}"
    [[ -n "$ORDERED_TESTS_STATUS_FILE" ]] || return 0
    {
        printf 'status=%s\n' "$status"
        printf 'timestamp=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        printf 'log_path=%s\n' "$LOG_PATH"
        if [[ -n "$note" ]]; then
            printf 'note=%s\n' "$note"
        fi
    } > "$ORDERED_TESTS_STATUS_FILE"
}

append_stage_summary() {
    local stage="$1"
    local action="$2"
    [[ -n "$ORDERED_TESTS_STAGE_SUMMARY_FILE" ]] || return 0
    printf '%s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$stage" "$action" >> "$ORDERED_TESTS_STAGE_SUMMARY_FILE"
}

on_exit() {
    local exit_code=$?
    if [[ "$exit_code" -eq 0 ]]; then
        write_status completed
    else
        write_status failed "exit_code=${exit_code}"
    fi
    return "$exit_code"
}
trap on_exit EXIT

# Mirror stdout/stderr to a dedicated ordered-tests log while preserving true exit codes.
exec > >(tee "$LOG_PATH") 2>&1

# Ordered host pytest runs should not inherit local runtime hardening toggles
# that are intended for deployed ingress paths.
export API_CLIENT_CIDR_ENFORCE_ENABLED=false
export TRANSPORT_ENFORCE_HTTPS=false
export METRICS_ENABLED=false
unset API_ALLOWED_CIDRS
unset OTEL_EXPORTER_OTLP_ENDPOINT
unset OTEL_EXPORTER_OTLP_METRICS_ENDPOINT
unset READINESS_DOWNSTREAM_ENDPOINTS
unset READINESS_DOWNSTREAM_TIMEOUT_SECONDS

export RATE_LIMIT_REDIS_DSN="redis://127.0.0.1:6379/0"

write_status running

echo '=== pre-test db bootstrap ==='
append_stage_summary pre-test-db-bootstrap running
{
    docker compose up -d db redis
    make seed
}
append_stage_summary pre-test-db-bootstrap completed
echo '--- stage complete: pre-test db bootstrap ---'

echo '=== unit/runtime smoke ==='
append_stage_summary unit-runtime-smoke running
{
    pytest -ra \
        tests/api/test_auth_and_rate_limiting.py \
        tests/api/test_api_contract_runtime.py \
        tests/runtime/test_shutdown_and_logging.py \
        tests/api/test_api_reference_baseline.py \
        tests/network/test_rate_limit_backend.py
}
append_stage_summary unit-runtime-smoke completed
echo '--- stage complete: unit/runtime smoke ---'

echo '=== contract ==='
append_stage_summary contract running
{
    pytest -ra \
        tests/api/test_api_contract_runtime.py \
        tests/api/test_api_reference_baseline.py \
        tests/api/test_api_versioning.py \
        tests/api/test_api_validation.py
}
append_stage_summary contract completed
echo '--- stage complete: contract ---'

echo '=== integration ==='
append_stage_summary integration running
{
    make test-targeted-integration
}
append_stage_summary integration completed
echo '--- stage complete: integration ---'

echo '=== migrations ==='
append_stage_summary migrations running
{
    alembic upgrade head
    alembic downgrade -1
    alembic upgrade head
    python scripts/ci/rules/data/check_alembic_down_revisions.py migrations/versions
}
append_stage_summary migrations completed
echo '--- stage complete: migrations ---'

echo '=== load ==='
append_stage_summary load running
{
    python scripts/load/run_api_load_tests.py \
        --output load-artifacts/api-load-baseline-local.json \
        --enforce-budgets
}
append_stage_summary load completed
echo '--- stage complete: load ---'
