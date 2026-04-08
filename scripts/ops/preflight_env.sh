#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

usage() {
  cat <<'USAGE'
Usage: ./scripts/ops/preflight_env.sh [--mode local|production] [--env-file PATH]

Checks required environment variables before local/prod startup entrypoints.
Mode detection order:
  1) --mode
  2) ENV=production -> production
  3) default local
USAGE
}

mode=""
env_file=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      [[ $# -ge 2 ]] || usage_error "--mode requires a value" usage
      mode="$2"
      shift 2
      ;;
    --env-file)
      [[ $# -ge 2 ]] || usage_error "--env-file requires a path" usage
      env_file="$2"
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

if [[ -n "$env_file" ]]; then
  [[ -f "$env_file" ]] || die "env file not found: $env_file"
  set -a
  # shellcheck disable=SC1090
  source "$env_file"
  set +a
fi

if [[ -z "$mode" ]]; then
  if [[ "${ENV:-}" == "production" ]]; then
    mode="production"
  else
    mode="local"
  fi
fi

if [[ "$mode" != "local" && "$mode" != "production" ]]; then
  die "unsupported mode: '$mode' (expected local|production)"
fi

missing=()

require_var() {
  local var_name="$1"
  local reason="$2"
  local value="${!var_name:-}"
  if [[ -z "${value// }" ]]; then
    missing+=("${var_name} (${reason})")
  fi
}

is_truthy() {
  local value="${1:-}"
  case "${value,,}" in
    true|1|yes|on) return 0 ;;
    *) return 1 ;;
  esac
}

is_weak_secret() {
  local value="${1:-}"
  local lowered="${value,,}"
  case "$lowered" in
    ""|changeme|change-me|default|password|password123|postgres|admin)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

if [[ "$mode" == "local" ]]; then
  if [[ -n "${ENV:-}" && "${ENV}" != "local" ]]; then
    missing+=("ENV (when mode=local, ENV must be unset or 'local'; got '${ENV}')")
  fi
else
  if [[ -n "$env_file" ]]; then
    missing+=("--env-file (non-local environments must source secrets from Docker/KMS/Vault, not .env files)")
  fi

  require_var "POSTGRES_DB" "production compose required"
  require_var "POSTGRES_USER" "production compose required"
  require_var "POSTGRES_PASSWORD" "production compose required"
  require_var "APP_IMAGE" "production compose required"
  require_var "DBT_IMAGE" "production compose required"
  require_var "PROJECT_DATABASE_NAME" "production compose required"
  require_var "DATABASE_URL" "production compose + app required"
  require_var "API_ROLE_SCOPES" "production compose + app required"
  require_var "RATE_LIMIT_REDIS_DSN" "production compose + app required"
  require_var "TRANSPORT_ENFORCE_HTTPS" "production compose + app required"
  require_var "TRUSTED_PROXY_ENABLED" "production compose + app required"
  require_var "TRUSTED_PROXY_SOURCES" "production compose + app required"
  require_var "TRANSPORT_HSTS_ENABLED" "production compose required unless waived in app config"
  require_var "ALERTMANAGER_SLACK_WEBHOOK_URL" "production compose required"
  require_var "ALERTMANAGER_SLACK_CHANNEL" "production compose required"
  require_var "ALERTMANAGER_RUNBOOK_URL" "production compose required"
  require_var "OTEL_COLLECTOR_IMAGE" "production compose required"
  require_var "TEMPO_IMAGE" "production compose required"
  require_var "GRAFANA_IMAGE" "production compose required"
  require_var "GRAFANA_BASE_URL" "production testing plan required"
  require_var "GRAFANA_ADMIN_USER" "production compose + grafana smoke required"
  require_var "GRAFANA_ADMIN_PASSWORD" "production compose + grafana smoke required"
  require_var "OTEL_EXPORTER_OTLP_ENDPOINT" "trace export required for observability smoke"
  require_var "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT" "metrics export required for observability smoke"

  require_var "IDEMPOTENCY_ENABLED" "app required when ENV is not local"
  require_var "IDEMPOTENCY_ENFORCE" "app required when ENV is not local"

  if [[ "${ENV:-}" != "production" ]]; then
    missing+=("ENV (mode=production requires ENV=production; got '${ENV:-<unset>}')")
  fi

  if [[ -n "${TRANSPORT_ENFORCE_HTTPS:-}" ]] && ! is_truthy "${TRANSPORT_ENFORCE_HTTPS}"; then
    missing+=("TRANSPORT_ENFORCE_HTTPS (must be true in production)")
  fi
  if [[ -n "${TRUSTED_PROXY_ENABLED:-}" ]] && ! is_truthy "${TRUSTED_PROXY_ENABLED}"; then
    missing+=("TRUSTED_PROXY_ENABLED (must be true in production)")
  fi

  if [[ -n "${TRANSPORT_HSTS_ENABLED:-}" ]] && ! is_truthy "${TRANSPORT_HSTS_ENABLED}"; then
    if ! is_truthy "${TRANSPORT_HSTS_WAIVED:-false}"; then
      missing+=("TRANSPORT_HSTS_ENABLED (must be true unless TRANSPORT_HSTS_WAIVED=true)")
    fi
  fi
  if [[ -n "${METRICS_ENABLED:-}" ]] && ! is_truthy "${METRICS_ENABLED}"; then
    missing+=("METRICS_ENABLED (must be true for production observability smoke)")
  fi
  if [[ -n "${METRICS_EXPORTER:-}" ]] && [[ "${METRICS_EXPORTER,,}" != "otlp" ]]; then
    missing+=("METRICS_EXPORTER (must be 'otlp' for production observability smoke)")
  fi

  has_api_source=false
  for key_source in API_KEYS API_KEY_HASHES API_KEY_SECRET_PATH API_KEY_TABLE; do
    if [[ -n "${!key_source:-}" ]]; then
      has_api_source=true
      break
    fi
  done
  if [[ "$has_api_source" == false ]]; then
    missing+=("API_KEYS/API_KEY_HASHES/API_KEY_SECRET_PATH/API_KEY_TABLE (set at least one source for non-local auth)")
  fi
  if is_weak_secret "${POSTGRES_PASSWORD:-}"; then
    missing+=("POSTGRES_PASSWORD (weak/default value blocked for non-local environments)")
  fi

  for secret_var in ALERTMANAGER_SLACK_WEBHOOK_URL; do
    if is_weak_secret "${!secret_var:-}"; then
      missing+=("${secret_var} (weak/default value blocked for non-local environments)")
    fi
  done
fi

if ((${#missing[@]} > 0)); then
  log_error "preflight failed for mode=${mode}. Missing/invalid variables:"
  for item in "${missing[@]}"; do
    log_error " - ${item}"
  done
  exit 1
fi

log_info "preflight passed for mode=${mode}."
