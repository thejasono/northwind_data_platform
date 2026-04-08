#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<USAGE
Usage: $(basename "$0") [options]

Options:
  --host <value>                 Target host/IP for API ingress checks (default: API_LAN_HOST)
  --api-port <value>             API ingress port (default: 8000)
  --allowed-label <value>        Label for allowed-source context (default: allowed-subnet)
  --disallowed-label <value>     Label for disallowed-source context (default: disallowed-subnet)
  --allowed-source <value>       Source bind address for allowed test (optional; validated local IP inside API_ALLOWED_CIDRS)
  --disallowed-source <value>    Source bind address for disallowed test (optional; validated local IP outside API_ALLOWED_CIDRS)
  --single-source                Run only allowed-source assertions
  --force-local-disallowed-check Run same-host disallowed probes for diagnostics only
  --api-health-path <value>      API health path (default: /health)
  --api-protected-path <value>   Optional protected API path (default: API_PROTECTED_PATH)
  --api-key <value>              API key for protected path checks (default: API_INGRESS_TEST_KEY or API_KEY)

Environment:
  API_LAN_HOST                   Default host when --host is omitted
  API_ALLOWED_CIDRS              Comma-separated allowlist used for source auto-selection and validation
  API_ALLOWED_SOURCE             Explicit allowed-source override when --allowed-source is omitted
  API_DISALLOWED_SOURCE          Explicit disallowed-source override when --disallowed-source is omitted
  API_REQUIRE_DISALLOWED_SOURCE  Require two-source mode when no disallowed local IP exists (default: true)
  API_PROTECTED_PATH             Default protected path when --api-protected-path is omitted
  API_INGRESS_TEST_KEY           Preferred default API key when --api-key is omitted
  API_KEY                        Fallback default API key when --api-key is omitted
USAGE
}

API_ALLOWED_CIDRS_RAW="$(printenv API_ALLOWED_CIDRS 2>/dev/null || true)"
API_ALLOWED_SOURCE_ENV="$(printenv API_ALLOWED_SOURCE 2>/dev/null || true)"
API_DISALLOWED_SOURCE_ENV="$(printenv API_DISALLOWED_SOURCE 2>/dev/null || true)"
API_REQUIRE_DISALLOWED_SOURCE_RAW="$(printenv API_REQUIRE_DISALLOWED_SOURCE 2>/dev/null || true)"
API_PROTECTED_PATH_ENV="$(printenv API_PROTECTED_PATH 2>/dev/null || true)"
API_INGRESS_TEST_KEY_ENV="$(printenv API_INGRESS_TEST_KEY 2>/dev/null || true)"
API_KEY_ENV="$(printenv API_KEY 2>/dev/null || true)"
[[ -z "$API_REQUIRE_DISALLOWED_SOURCE_RAW" ]] && API_REQUIRE_DISALLOWED_SOURCE_RAW=true

HOST=""
HOST_SOURCE=""
API_PORT="8000"
ALLOWED_LABEL="allowed-subnet"
DISALLOWED_LABEL="disallowed-subnet"
ALLOWED_SOURCE=""
ALLOWED_SOURCE_SOURCE=""
DISALLOWED_SOURCE=""
DISALLOWED_SOURCE_SOURCE=""
SINGLE_SOURCE_MODE=0
FORCE_LOCAL_DISALLOWED_CHECK=0
TARGET_IS_LOCAL=0
API_HEALTH_PATH="/health"
API_PROTECTED_PATH=""
API_PROTECTED_PATH_SOURCE=""
API_KEY=""
API_KEY_SOURCE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; HOST_SOURCE="CLI"; shift 2 ;;
    --api-port) API_PORT="$2"; shift 2 ;;
    --allowed-label) ALLOWED_LABEL="$2"; shift 2 ;;
    --disallowed-label) DISALLOWED_LABEL="$2"; shift 2 ;;
    --allowed-source) ALLOWED_SOURCE="$2"; ALLOWED_SOURCE_SOURCE="CLI"; shift 2 ;;
    --disallowed-source) DISALLOWED_SOURCE="$2"; DISALLOWED_SOURCE_SOURCE="CLI"; shift 2 ;;
    --single-source) SINGLE_SOURCE_MODE=1; shift ;;
    --force-local-disallowed-check) FORCE_LOCAL_DISALLOWED_CHECK=1; shift ;;
    --api-health-path) API_HEALTH_PATH="$2"; shift 2 ;;
    --api-protected-path) API_PROTECTED_PATH="$2"; API_PROTECTED_PATH_SOURCE="CLI"; shift 2 ;;
    --api-key) API_KEY="$2"; API_KEY_SOURCE="CLI"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if ! command -v python3 >/dev/null 2>&1 && ! command -v python >/dev/null 2>&1; then
  echo "ERROR: python3 or python is required for CIDR matching." >&2
  exit 2
fi
PYTHON_BIN="python3"
if ! command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

split_csv() {
  local raw="$1"
  local -n out_ref="$2"
  out_ref=()
  while IFS= read -r item || [[ -n "$item" ]]; do
    item="$(printf '%s' "$item" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    [[ -z "$item" ]] && continue
    out_ref+=("$item")
  done < <(printf '%s' "$raw" | tr ',' '\n')
}

ip_in_cidr() {
  local ip="$1"
  local cidr="$2"
  "$PYTHON_BIN" - "$ip" "$cidr" <<'PY'
import ipaddress
import sys
ip = ipaddress.ip_address(sys.argv[1])
net = ipaddress.ip_network(sys.argv[2], strict=False)
print('1' if ip in net else '0')
PY
}

ip_in_any_cidr() {
  local ip="$1"
  shift
  local cidr
  for cidr in "$@"; do
    if [[ "$(ip_in_cidr "$ip" "$cidr")" == "1" ]]; then
      return 0
    fi
  done
  return 1
}

list_local_ipv4_addrs() {
  ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1
}

contains_exact() {
  local needle="$1"
  shift
  local item
  for item in "$@"; do
    [[ "$item" == "$needle" ]] && return 0
  done
  return 1
}

require_local_ip() {
  local ip="$1"
  local context="$2"
  shift 2
  if ! contains_exact "$ip" "$@"; then
    echo "ERROR: ${context} ${ip} is not assigned to a local interface on this machine." >&2
    exit 2
  fi
}

validate_source_against_policy() {
  local ip="$1"
  local context="$2"
  local expect_in_allowed="$3"
  local source_origin="$4"
  local allowed_cidrs_serialized="$5"
  shift 5
  local -a local_ips=("$@")
  local -a allowed_cidrs=()

  split_csv "$allowed_cidrs_serialized" allowed_cidrs
  require_local_ip "$ip" "$context" "${local_ips[@]}"

  if [[ "${#allowed_cidrs[@]}" -eq 0 ]]; then
    echo "ERROR: ${context} ${source_origin} requires API_ALLOWED_CIDRS for ingress policy validation." >&2
    exit 2
  fi

  if ip_in_any_cidr "$ip" "${allowed_cidrs[@]}"; then
    if [[ "$expect_in_allowed" -ne 1 ]]; then
      echo "ERROR: ${context} ${ip} must be outside API_ALLOWED_CIDRS=${API_ALLOWED_CIDRS_RAW}." >&2
      exit 2
    fi
  else
    if [[ "$expect_in_allowed" -eq 1 ]]; then
      echo "ERROR: ${context} ${ip} must be inside API_ALLOWED_CIDRS=${API_ALLOWED_CIDRS_RAW}." >&2
      exit 2
    fi
  fi
}

normalize_bool() {
  case "${1,,}" in
    1|true|yes|y|on) echo "true" ;;
    0|false|no|n|off) echo "false" ;;
    *) echo "ERROR: API_REQUIRE_DISALLOWED_SOURCE must be true or false, got: $1" >&2; exit 2 ;;
  esac
}

resolve_host() {
  if [[ -z "$HOST" && -n "${API_LAN_HOST:-}" ]]; then
    HOST="$API_LAN_HOST"
    HOST_SOURCE="env(API_LAN_HOST)"
  fi
  if [[ -z "$HOST" ]]; then
    echo "ERROR: --host is required when API_LAN_HOST is unset." >&2
    exit 2
  fi
  [[ -z "$HOST_SOURCE" ]] && HOST_SOURCE="CLI"
  return 0
}

resolve_protected_path_and_key() {
  if [[ -z "$API_PROTECTED_PATH" && -n "$API_PROTECTED_PATH_ENV" ]]; then
    API_PROTECTED_PATH="$API_PROTECTED_PATH_ENV"
    API_PROTECTED_PATH_SOURCE="env(API_PROTECTED_PATH)"
  fi
  if [[ -n "$API_PROTECTED_PATH" ]]; then
    if [[ -z "$API_KEY" && -n "$API_INGRESS_TEST_KEY_ENV" ]]; then
      API_KEY="$API_INGRESS_TEST_KEY_ENV"
      API_KEY_SOURCE="env(API_INGRESS_TEST_KEY)"
    fi
    if [[ -z "$API_KEY" && -n "$API_KEY_ENV" ]]; then
      API_KEY="$API_KEY_ENV"
      API_KEY_SOURCE="env(API_KEY)"
    fi
    if [[ -z "$API_KEY" ]]; then
      echo "ERROR: protected path ${API_PROTECTED_PATH} requires --api-key, API_INGRESS_TEST_KEY, or API_KEY." >&2
      exit 2
    fi
  fi
  [[ -n "$API_PROTECTED_PATH" && -z "$API_PROTECTED_PATH_SOURCE" ]] && API_PROTECTED_PATH_SOURCE="CLI"
  [[ -n "$API_KEY" && -z "$API_KEY_SOURCE" ]] && API_KEY_SOURCE="CLI"
  return 0
}

detect_topology() {
  local -a local_ips=()
  mapfile -t local_ips < <(list_local_ipv4_addrs)

  if contains_exact "$HOST" "${local_ips[@]}"; then
    TARGET_IS_LOCAL=1
  else
    TARGET_IS_LOCAL=0
  fi
}

resolve_sources() {
  local -a local_ips=()
  mapfile -t local_ips < <(list_local_ipv4_addrs)

  local -a allowed_cidrs=()
  split_csv "$API_ALLOWED_CIDRS_RAW" allowed_cidrs

  local require_disallowed_source
  require_disallowed_source="$(normalize_bool "$API_REQUIRE_DISALLOWED_SOURCE_RAW")"

  if [[ -z "$ALLOWED_SOURCE" && -n "$API_ALLOWED_SOURCE_ENV" ]]; then
    ALLOWED_SOURCE="$API_ALLOWED_SOURCE_ENV"
    ALLOWED_SOURCE_SOURCE="env(API_ALLOWED_SOURCE)"
  fi

  if [[ -z "$DISALLOWED_SOURCE" && -n "$API_DISALLOWED_SOURCE_ENV" ]]; then
    DISALLOWED_SOURCE="$API_DISALLOWED_SOURCE_ENV"
    DISALLOWED_SOURCE_SOURCE="env(API_DISALLOWED_SOURCE)"
  fi

  if [[ -z "$ALLOWED_SOURCE" ]]; then
    if [[ "${#allowed_cidrs[@]}" -eq 0 ]]; then
      echo "ERROR: allowed source resolution requires --allowed-source, API_ALLOWED_SOURCE, or API_ALLOWED_CIDRS." >&2
      exit 2
    fi

    local ip
    for ip in "${local_ips[@]}"; do
      if ip_in_any_cidr "$ip" "${allowed_cidrs[@]}"; then
        ALLOWED_SOURCE="$ip"
        ALLOWED_SOURCE_SOURCE="auto-detected from local interfaces via API_ALLOWED_CIDRS"
        break
      fi
    done

    if [[ -z "$ALLOWED_SOURCE" ]]; then
      echo "ERROR: could not auto-select allowed source. No local IP matched API_ALLOWED_CIDRS=${API_ALLOWED_CIDRS_RAW}." >&2
      exit 2
    fi
  fi

  validate_source_against_policy "$ALLOWED_SOURCE" "allowed source" 1 "$ALLOWED_SOURCE_SOURCE" "$API_ALLOWED_CIDRS_RAW" "${local_ips[@]}"

  if [[ "$SINGLE_SOURCE_MODE" -eq 1 ]]; then
    DISALLOWED_SOURCE=""
    DISALLOWED_SOURCE_SOURCE="forced by CLI(--single-source)"
    return 0
  fi

  if [[ -n "$DISALLOWED_SOURCE" ]]; then
    validate_source_against_policy "$DISALLOWED_SOURCE" "disallowed source" 0 "$DISALLOWED_SOURCE_SOURCE" "$API_ALLOWED_CIDRS_RAW" "${local_ips[@]}"
    return 0
  fi

  if [[ "$TARGET_IS_LOCAL" -eq 1 && "$FORCE_LOCAL_DISALLOWED_CHECK" -eq 0 ]]; then
    SINGLE_SOURCE_MODE=1
    DISALLOWED_SOURCE=""
    DISALLOWED_SOURCE_SOURCE="same-host mode: local disallowed-source check not meaningful"
    return 0
  fi

  if [[ "${#allowed_cidrs[@]}" -eq 0 ]]; then
    echo "ERROR: disallowed source resolution requires --disallowed-source, API_DISALLOWED_SOURCE, or API_ALLOWED_CIDRS." >&2
    exit 2
  fi

  local ip
  for ip in "${local_ips[@]}"; do
    if [[ "$ip" == "$ALLOWED_SOURCE" ]]; then
      continue
    fi
    if ! ip_in_any_cidr "$ip" "${allowed_cidrs[@]}"; then
      DISALLOWED_SOURCE="$ip"
      DISALLOWED_SOURCE_SOURCE="auto-detected from local interfaces outside API_ALLOWED_CIDRS"
      break
    fi
  done

  if [[ -n "$DISALLOWED_SOURCE" ]]; then
    validate_source_against_policy "$DISALLOWED_SOURCE" "disallowed source" 0 "$DISALLOWED_SOURCE_SOURCE" "$API_ALLOWED_CIDRS_RAW" "${local_ips[@]}"
    return 0
  fi

  if [[ "$require_disallowed_source" == "false" ]]; then
    SINGLE_SOURCE_MODE=1
    if [[ "$TARGET_IS_LOCAL" -eq 1 && "$FORCE_LOCAL_DISALLOWED_CHECK" -eq 1 ]]; then
      DISALLOWED_SOURCE_SOURCE="fallback(single-source permitted by API_REQUIRE_DISALLOWED_SOURCE=false; no diagnostic local disallowed source found)"
    else
      DISALLOWED_SOURCE_SOURCE="fallback(single-source permitted by API_REQUIRE_DISALLOWED_SOURCE=false)"
    fi
    return 0
  fi

  echo "ERROR: could not auto-select disallowed source. No extra local IP exists outside API_ALLOWED_CIDRS=${API_ALLOWED_CIDRS_RAW}." >&2
  echo "       Set API_REQUIRE_DISALLOWED_SOURCE=false to allow automatic single-source fallback, or pass --single-source explicitly." >&2
  if [[ "$TARGET_IS_LOCAL" -eq 1 && "$FORCE_LOCAL_DISALLOWED_CHECK" -eq 1 ]]; then
    echo "       Same-host diagnostic mode still requires a real local IP outside API_ALLOWED_CIDRS." >&2
  fi
  exit 2
}

http_probe() {
  local url="$1"
  local source_ip="$2"
  local api_key="${3:-}"
  local http_code=""
  local curl_exit=0
  local curl_stderr=""
  local stderr_file

  stderr_file="$(mktemp)"
  if [[ -n "$api_key" ]]; then
    if http_code="$(curl -sS -o /dev/null -w "%{http_code}" --max-time 8 --interface "$source_ip" -H "X-API-Key: ${api_key}" "$url" 2>"$stderr_file")"; then
      curl_exit=0
    else
      curl_exit=$?
    fi
  else
    if http_code="$(curl -sS -o /dev/null -w "%{http_code}" --max-time 8 --interface "$source_ip" "$url" 2>"$stderr_file")"; then
      curl_exit=0
    else
      curl_exit=$?
    fi
  fi
  curl_stderr="$(tr '\n' ' ' < "$stderr_file" | sed 's/[[:space:]]\+/ /g; s/^ //; s/ $//')"
  rm -f "$stderr_file"

  if [[ "$curl_exit" -eq 0 ]]; then
    printf 'HTTP|%s|http response\n' "$http_code"
    return 0
  fi

  case "$curl_exit" in
    45)
      printf 'BIND_ERROR|%s|%s\n' "$http_code" "curl interface bind failed${curl_stderr:+: $curl_stderr}"
      ;;
    7)
      printf 'CONNECT_ERROR|%s|%s\n' "$http_code" "curl connect failed${curl_stderr:+: $curl_stderr}"
      ;;
    28)
      printf 'BLOCKED|%s|%s\n' "$http_code" "curl timed out/no response${curl_stderr:+: $curl_stderr}"
      ;;
    52|56)
      printf 'BLOCKED|%s|%s\n' "$http_code" "connection closed/no response${curl_stderr:+: $curl_stderr}"
      ;;
    6)
      printf 'ROUTE_ERROR|%s|%s\n' "$http_code" "host resolution failed${curl_stderr:+: $curl_stderr}"
      ;;
    *)
      printf 'CURL_ERROR|%s|curl exit %s%s\n' "$http_code" "$curl_exit" "${curl_stderr:+: $curl_stderr}"
      ;;
  esac
}

probe_kind() {
  printf '%s' "${1%%|*}"
}

probe_http_code() {
  local rest="${1#*|}"
  printf '%s' "${rest%%|*}"
}

probe_detail() {
  local rest="${1#*|}"
  rest="${rest#*|}"
  printf '%s' "$rest"
}

format_probe_result() {
  local probe="$1"
  local kind http_code detail
  kind="$(probe_kind "$probe")"
  http_code="$(probe_http_code "$probe")"
  detail="$(probe_detail "$probe")"

  case "$kind" in
    HTTP) printf 'HTTP %s' "$http_code" ;;
    BIND_ERROR) printf 'bind error (%s)' "$detail" ;;
    CONNECT_ERROR) printf 'connect failure (%s)' "$detail" ;;
    ROUTE_ERROR) printf 'route failure (%s)' "$detail" ;;
    BLOCKED) printf 'blocked/no-response (%s)' "$detail" ;;
    CURL_ERROR) printf 'curl error (%s)' "$detail" ;;
    *) printf '%s' "$probe" ;;
  esac
}

check_expect_success() {
  local label="$1" probe="$2" route="$3"
  local kind http_code formatted
  kind="$(probe_kind "$probe")"
  http_code="$(probe_http_code "$probe")"
  formatted="$(format_probe_result "$probe")"

  if [[ "$kind" == "HTTP" && "$http_code" =~ ^[23][0-9][0-9]$ ]]; then
    echo "PASS [api:${route}][$label] ${formatted}"
    return 0
  fi

  echo "FAIL [api:${route}][$label] expected 2xx/3xx, got ${formatted}"
  return 1
}

check_expect_blocked() {
  local label="$1" probe="$2" route="$3"
  local kind http_code formatted
  kind="$(probe_kind "$probe")"
  http_code="$(probe_http_code "$probe")"
  formatted="$(format_probe_result "$probe")"

  if [[ "$kind" == "HTTP" && "$http_code" == "403" ]]; then
    echo "PASS [api:${route}][$label] ${formatted}"
    return 0
  fi
  if [[ "$kind" == "BLOCKED" ]]; then
    echo "PASS [api:${route}][$label] ${formatted}"
    return 0
  fi

  echo "FAIL [api:${route}][$label] expected blocked/403, got ${formatted}"
  return 1
}

check_expect_diagnostic_disallowed() {
  local label="$1" probe="$2" route="$3"
  local kind http_code formatted
  kind="$(probe_kind "$probe")"
  http_code="$(probe_http_code "$probe")"
  formatted="$(format_probe_result "$probe")"

  if [[ "$kind" == "HTTP" && "$http_code" == "403" ]]; then
    echo "PASS [api:${route}][$label][diagnostic-only] ${formatted}"
    return 0
  fi
  if [[ "$kind" == "BLOCKED" ]]; then
    echo "PASS [api:${route}][$label][diagnostic-only] ${formatted}"
    return 0
  fi
  if [[ "$kind" == "HTTP" && "$http_code" == "200" ]]; then
    echo "WARN [api:${route}][$label][diagnostic-only] inconclusive topology-bypassed result: ${formatted}"
    return 0
  fi

  echo "WARN [api:${route}][$label][diagnostic-only] inconclusive result: ${formatted}"
  return 0
}

resolve_host
resolve_protected_path_and_key
detect_topology
resolve_sources

failures=0
api_health_url="http://${HOST}:${API_PORT}${API_HEALTH_PATH}"
TOPOLOGY_MODE="remote-target"
[[ "$TARGET_IS_LOCAL" -eq 1 ]] && TOPOLOGY_MODE="same-host"
RUN_DIAGNOSTIC_LOCAL_DISALLOWED=0
if [[ "$TARGET_IS_LOCAL" -eq 1 && "$SINGLE_SOURCE_MODE" -eq 0 && "$FORCE_LOCAL_DISALLOWED_CHECK" -eq 1 ]]; then
  RUN_DIAGNOSTIC_LOCAL_DISALLOWED=1
fi

echo "Target host: ${HOST}:${API_PORT} [${HOST_SOURCE}]"
echo "Topology mode: ${TOPOLOGY_MODE}"
echo "Allowed source binding: ${ALLOWED_SOURCE} [${ALLOWED_SOURCE_SOURCE}]"
if [[ "$SINGLE_SOURCE_MODE" -eq 0 ]]; then
  echo "Disallowed source binding: ${DISALLOWED_SOURCE} [${DISALLOWED_SOURCE_SOURCE}]"
else
  echo "Disallowed source binding: <skipped> [${DISALLOWED_SOURCE_SOURCE}]"
fi
if [[ -n "$API_PROTECTED_PATH" ]]; then
  echo "Protected path: ${API_PROTECTED_PATH} [${API_PROTECTED_PATH_SOURCE}]"
  echo "API key source: ${API_KEY_SOURCE}"
fi
if [[ "$RUN_DIAGNOSTIC_LOCAL_DISALLOWED" -eq 1 ]]; then
  echo "WARNING: same-host diagnostic disallowed checks may bypass Docker-published ingress and produce false allowed results. Treat them as non-authoritative topology diagnostics only."
fi

if ss -ltn | awk '{print $4}' | grep -qE "(^|:)${API_PORT}$"; then
  echo "PASS [topology] local listener detected on tcp/${API_PORT}"
else
  echo "FAIL [topology] no local listener detected on tcp/${API_PORT}"
  failures=$((failures + 1))
fi

allowed_status="$(http_probe "$api_health_url" "$ALLOWED_SOURCE")"
check_expect_success "$ALLOWED_LABEL" "$allowed_status" "$API_HEALTH_PATH" || failures=$((failures + 1))

if [[ "$SINGLE_SOURCE_MODE" -eq 0 ]]; then
  disallowed_status="$(http_probe "$api_health_url" "$DISALLOWED_SOURCE")"
  if [[ "$RUN_DIAGNOSTIC_LOCAL_DISALLOWED" -eq 1 ]]; then
    check_expect_diagnostic_disallowed "$DISALLOWED_LABEL" "$disallowed_status" "$API_HEALTH_PATH"
  else
    check_expect_blocked "$DISALLOWED_LABEL" "$disallowed_status" "$API_HEALTH_PATH" || failures=$((failures + 1))
  fi
fi

if [[ -n "$API_PROTECTED_PATH" ]]; then
  protected_url="http://${HOST}:${API_PORT}${API_PROTECTED_PATH}"
  protected_allowed_status="$(http_probe "$protected_url" "$ALLOWED_SOURCE" "$API_KEY")"
  check_expect_success "$ALLOWED_LABEL" "$protected_allowed_status" "$API_PROTECTED_PATH" || failures=$((failures + 1))

  if [[ "$SINGLE_SOURCE_MODE" -eq 0 ]]; then
    protected_disallowed_status="$(http_probe "$protected_url" "$DISALLOWED_SOURCE" "$API_KEY")"
    if [[ "$RUN_DIAGNOSTIC_LOCAL_DISALLOWED" -eq 1 ]]; then
      check_expect_diagnostic_disallowed "$DISALLOWED_LABEL" "$protected_disallowed_status" "$API_PROTECTED_PATH"
    else
      check_expect_blocked "$DISALLOWED_LABEL" "$protected_disallowed_status" "$API_PROTECTED_PATH" || failures=$((failures + 1))
    fi
  fi
fi

if [[ "$failures" -gt 0 ]]; then
  echo "RESULT: FAIL (${failures} checks failed)."
  exit 1
fi

echo "RESULT: PASS"
