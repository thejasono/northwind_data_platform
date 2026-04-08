#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<USAGE
Usage: $(basename "$0") --host <ip-or-hostname> [options]

Default behavior validates API ingress only (production-authoritative).
Add --include-pgadmin for optional non-production pgAdmin checks.

Options:
  --host <value>                 Target host/IP for ingress checks (required)
  --api-port <value>             API ingress port (default: 8000)
  --pgadmin-port <value>         pgAdmin HTTPS ingress port (default: 5443)
  --allowed-label <value>        Label for allowed-source context (default: allowed-subnet)
  --disallowed-label <value>     Label for disallowed-source context (default: disallowed-subnet)
  --allowed-source <value>       Source bind address for allowed test (required)
  --disallowed-source <value>    Source bind address for disallowed test (required unless --single-source)
  --single-source                Run only allowed-source assertions
  --api-protected-path <value>   Optional protected API path
  --api-key <value>              API key for protected route checks
  --include-pgadmin              Run optional pgAdmin checks (non-production)
USAGE
}

HOST=""
API_PORT="8000"
PGADMIN_PORT="5443"
ALLOWED_LABEL="allowed-subnet"
DISALLOWED_LABEL="disallowed-subnet"
ALLOWED_SOURCE=""
DISALLOWED_SOURCE=""
SINGLE_SOURCE_MODE=0
API_PROTECTED_PATH=""
API_KEY=""
INCLUDE_PGADMIN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --api-port) API_PORT="$2"; shift 2 ;;
    --pgadmin-port) PGADMIN_PORT="$2"; shift 2 ;;
    --allowed-label) ALLOWED_LABEL="$2"; shift 2 ;;
    --disallowed-label) DISALLOWED_LABEL="$2"; shift 2 ;;
    --allowed-source) ALLOWED_SOURCE="$2"; shift 2 ;;
    --disallowed-source) DISALLOWED_SOURCE="$2"; shift 2 ;;
    --single-source) SINGLE_SOURCE_MODE=1; shift ;;
    --api-protected-path) API_PROTECTED_PATH="$2"; shift 2 ;;
    --api-key) API_KEY="$2"; shift 2 ;;
    --include-pgadmin) INCLUDE_PGADMIN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

api_cmd=("${SCRIPT_DIR}/verify_api_ingress_policy.sh" --api-port "$API_PORT" --allowed-label "$ALLOWED_LABEL" --disallowed-label "$DISALLOWED_LABEL")
[[ -n "$HOST" ]] && api_cmd+=(--host "$HOST")
[[ -n "$ALLOWED_SOURCE" ]] && api_cmd+=(--allowed-source "$ALLOWED_SOURCE")
if [[ "$SINGLE_SOURCE_MODE" -eq 1 ]]; then
  api_cmd+=(--single-source)
elif [[ -n "$DISALLOWED_SOURCE" ]]; then
  api_cmd+=(--disallowed-source "$DISALLOWED_SOURCE")
fi
if [[ -n "$API_PROTECTED_PATH" ]]; then
  api_cmd+=(--api-protected-path "$API_PROTECTED_PATH")
  [[ -n "$API_KEY" ]] && api_cmd+=(--api-key "$API_KEY")
fi
"${api_cmd[@]}"

if [[ "$INCLUDE_PGADMIN" -eq 0 ]]; then
  echo "INFO [scope] pgAdmin checks skipped (default API-only mode)."
  exit 0
fi

probe_pg() {
  local url="$1" source_ip="$2" out
  out="$(curl -k -sS -o /dev/null -w "%{http_code}" --max-time 8 --interface "$source_ip" "$url" 2>/dev/null || true)"
  [[ -z "$out" || "$out" == "000" ]] && echo BLOCKED || echo "$out"
}

check_ok() { [[ "$1" == BLOCKED ]] && return 1; [[ "$1" =~ ^[23][0-9][0-9]$ ]]; }
check_blocked() { [[ "$1" == BLOCKED || "$1" == 403 ]]; }

failures=0
allowed="$(probe_pg "https://${HOST}:${PGADMIN_PORT}/browser/" "$ALLOWED_SOURCE")"
if check_ok "$allowed"; then echo "PASS [pgadmin][$ALLOWED_LABEL] $allowed"; else echo "FAIL [pgadmin][$ALLOWED_LABEL] $allowed"; failures=$((failures+1)); fi
if [[ "$SINGLE_SOURCE_MODE" -eq 0 ]]; then
  denied="$(probe_pg "https://${HOST}:${PGADMIN_PORT}/browser/" "$DISALLOWED_SOURCE")"
  if check_blocked "$denied"; then echo "PASS [pgadmin][$DISALLOWED_LABEL] $denied"; else echo "FAIL [pgadmin][$DISALLOWED_LABEL] $denied"; failures=$((failures+1)); fi
fi

[[ "$failures" -eq 0 ]] || exit 1
