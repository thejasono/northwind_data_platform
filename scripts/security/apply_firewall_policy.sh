#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

STATE_DIR="${NORTHWIND_FW_STATE_DIR:-${SCRIPT_DIR}/.state}"
STATE_FILE="${STATE_DIR}/firewall_policy.state"
RULE_COMMENT="northwind-fw"
MANAGED_CHAIN="NORTHWIND-FW"

FIREWALL_SCOPE="${FIREWALL_SCOPE:-api-only}"
PGADMIN_ALLOWED_CIDRS_RAW="${PGADMIN_EDGE_ALLOWED_CIDRS:-${TRUSTED_CIDR:-192.168.20.0/24}}"
API_ALLOWED_CIDRS_RAW="${API_ALLOWED_CIDRS:-${TRUSTED_CIDR:-192.168.20.0/24}}"
PGADMIN_EDGE_ALLOWED_CIDRS="${PGADMIN_ALLOWED_CIDRS_RAW}"
API_ALLOWED_CIDRS="${API_ALLOWED_CIDRS_RAW}"
PGADMIN_PORT="${PGADMIN_PORT:-${PGADMIN_HTTPS_HOST_PORT:-5443}}"
API_PORT="${API_PORT:-8000}"
DB_PORT="${DB_PORT:-55432}"
DRY_RUN="${DRY_RUN:-0}"
PYTHON_BIN=""

usage() {
  cat <<USAGE
Usage: $(basename "$0") [print|apply|rollback]

Actions:
  print     Print the effective firewall policy (default; no changes made).
  apply     Apply managed host firewall policy (non-destructive to unrelated rules; exits non-zero if stale managed rules remain).
  rollback  Remove firewall rules managed by this script.

Environment:
  FIREWALL_SCOPE            Firewall mode: api-only (default) or full.
  API_ALLOWED_CIDRS         Comma-separated CIDRs allowed to reach API ingress.
  PGADMIN_EDGE_ALLOWED_CIDRS  Comma-separated CIDRs allowed to reach pgAdmin ingress (full mode only).
  TRUSTED_CIDR              Legacy fallback CIDR used only when allowlist vars are unset.
  API_PORT                  API TCP port (default: 8000)
  PGADMIN_PORT              pgAdmin TCP port (default: PGADMIN_HTTPS_HOST_PORT or 5443; full mode only)
  DB_PORT                   Database TCP port (default: 55432)
  NORTHWIND_FW_STATE_DIR    State directory (default: scripts/security/.state)
USAGE
}

warn() { printf 'WARNING: %s\n' "$*" >&2; }
has_cmd() { command -v "$1" >/dev/null 2>&1; }

validate_cidr() {
  local variable_name="$1"
  local cidr="$2"
  if ! "$PYTHON_BIN" - "$cidr" <<'PY' >/dev/null 2>&1
import ipaddress
import sys
ipaddress.ip_network(sys.argv[1], strict=False)
PY
  then
    echo "ERROR: invalid CIDR in ${variable_name}: ${cidr}" >&2
    return 1
  fi
}

validate_cidr_list() {
  local variable_name="$1"
  shift
  local cidr
  for cidr in "$@"; do
    validate_cidr "$variable_name" "$cidr" || return 1
  done
}

split_cidrs() {
  local raw="$1"
  local -n out_ref="$2"
  out_ref=()
  while IFS= read -r cidr || [[ -n "$cidr" ]]; do
    cidr="$(printf '%s' "$cidr" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    [[ -z "$cidr" ]] && continue
    out_ref+=("$cidr")
  done < <(printf '%s' "$raw" | tr ',' '\n')
}

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
    return 0
  fi
  "$@"
}

ensure_docker_user_chain() { run_cmd iptables -N DOCKER-USER >/dev/null 2>&1 || true; }
ensure_managed_chain() { run_cmd iptables -N "$MANAGED_CHAIN" >/dev/null 2>&1 || true; }
flush_managed_chain() { run_cmd iptables -F "$MANAGED_CHAIN" >/dev/null 2>&1 || true; }

remove_managed_docker_user_rules() {
  local rules changed=1 line spec
  if [[ "$DRY_RUN" -eq 1 ]] && ! has_cmd iptables; then
    warn "iptables not found; skipping managed DOCKER-USER cleanup preview"
    return 0
  fi

  # Remove all managed entries by canonical rule-spec (iptables -S), not
  # line-number parsing from iptables -L output, which can hide comments.
  while [[ "$changed" -eq 1 ]]; do
    changed=0
    rules="$(iptables -S DOCKER-USER 2>/dev/null || true)"
    [[ -z "$rules" ]] && return 0

    while IFS= read -r line; do
      [[ "$line" == -A\ DOCKER-USER\ * ]] || continue
      if [[ "$line" == *"$RULE_COMMENT"* ]] || [[ "$line" == *"-j $MANAGED_CHAIN"* ]]; then
        spec="${line#-A DOCKER-USER }"
        # iptables -S emits quoted arguments (for example comment strings with
        # spaces). Re-parse the canonical rule spec so quoted tokens remain
        # intact when deleting.
        if eval "set -- $spec"; then
          run_cmd iptables -D DOCKER-USER "$@" >/dev/null 2>&1 || true
          changed=1
        fi
      fi
    done <<< "$rules"
  done
}

remove_managed_chain_rules() {
  local numbered
  if [[ "$DRY_RUN" -eq 1 ]] && ! has_cmd iptables; then
    warn "iptables not found; skipping managed ${MANAGED_CHAIN} cleanup preview"
    return 0
  fi

  numbered="$(iptables -L "$MANAGED_CHAIN" --line-numbers -n 2>/dev/null || true)"
  [[ -z "$numbered" ]] && return 0

  mapfile -t indices < <(printf '%s\n' "$numbered" | awk -v marker="$RULE_COMMENT" '
    $1 ~ /^[0-9]+$/ && index($0, marker) { print $1 }
  ' | sort -rn)

  local idx
  for idx in "${indices[@]}"; do
    run_cmd iptables -D "$MANAGED_CHAIN" "$idx" >/dev/null 2>&1 || true
  done
}

collect_residual_managed_rules() {
  if [[ "$DRY_RUN" -eq 1 ]] && ! has_cmd iptables; then
    return 0
  fi

  local line
  while IFS= read -r line; do
    [[ "$line" == *"${RULE_COMMENT}"* ]] || continue
    [[ "$line" == "-A ${MANAGED_CHAIN} "* ]] && continue
    if [[ "$line" == "-A DOCKER-USER "* ]] && [[ "$line" == *"-j ${MANAGED_CHAIN}"* ]] && [[ "$line" == *"${RULE_COMMENT} jump"* ]]; then
      continue
    fi
    printf '%s\n' "$line"
  done < <(iptables -S 2>/dev/null || true)
}

print_residual_managed_rules_status() {
  local residual_rules
  residual_rules="$(collect_residual_managed_rules || true)"

  echo
  echo "Residual managed-rule status (outside ${MANAGED_CHAIN}):"
  if [[ -n "$residual_rules" ]]; then
    echo "  WARNING: unexpected northwind-managed rules detected outside ${MANAGED_CHAIN}:"
    printf '%s\n' "$residual_rules" | sed 's/^/    /'
  else
    echo "  OK: no unexpected northwind-managed rules found outside ${MANAGED_CHAIN}."
  fi
}

count_residual_managed_rules() {
  collect_residual_managed_rules | sed '/^[[:space:]]*$/d' | wc -l
}

remove_managed_ufw_rules() {
  local numbered
  if [[ "$DRY_RUN" -eq 1 ]] && ! has_cmd ufw; then
    warn "ufw not found; skipping managed UFW cleanup preview"
    return 0
  fi

  numbered="$(ufw status numbered 2>/dev/null || true)"
  [[ -z "$numbered" ]] && return 0

  mapfile -t indices < <(printf '%s\n' "$numbered" | awk -v marker="$RULE_COMMENT" '
    index($0, marker) {
      gsub(/\[/, "", $1)
      gsub(/\]/, "", $1)
      if ($1 ~ /^[0-9]+$/) print $1
    }
  ' | sort -rn)

  local idx
  for idx in "${indices[@]}"; do
    run_cmd ufw --force delete "$idx" >/dev/null 2>&1 || true
  done
}

remove_legacy_port_artifacts() {
  # Historical misconfiguration used pgAdmin port 54432 in managed rules.
  local numbered
  numbered="$(iptables -L "$MANAGED_CHAIN" --line-numbers -n 2>/dev/null || true)"
  [[ -z "$numbered" ]] && return 0

  mapfile -t indices < <(printf '%s\n' "$numbered" | awk -v marker="$RULE_COMMENT" '
    $1 ~ /^[0-9]+$/ && index($0, marker) && index($0, "dpt:54432") { print $1 }
  ' | sort -rn)

  local idx
  for idx in "${indices[@]}"; do
    run_cmd iptables -D "$MANAGED_CHAIN" "$idx" >/dev/null 2>&1 || true
  done
}

write_state() {
  [[ "$DRY_RUN" -eq 1 ]] && return 0
  mkdir -p "$STATE_DIR"
  cat >"$STATE_FILE" <<STATE
FIREWALL_SCOPE=${FIREWALL_SCOPE}
PGADMIN_EDGE_ALLOWED_CIDRS=${PGADMIN_EDGE_ALLOWED_CIDRS}
API_ALLOWED_CIDRS=${API_ALLOWED_CIDRS}
PGADMIN_PORT=${PGADMIN_PORT}
API_PORT=${API_PORT}
DB_PORT=${DB_PORT}
STATE
}

read_state() {
  [[ -f "$STATE_FILE" ]] || return 1
  # shellcheck source=/dev/null
  source "$STATE_FILE"
  return 0
}

show_policy() {
  echo "Firewall policy target:"
  echo "  FIREWALL_SCOPE=${FIREWALL_SCOPE}"
  echo "  API_ALLOWED_CIDRS=${API_ALLOWED_CIDRS}"
  echo "  API_PORT=${API_PORT}"
  echo "  DB_PORT=${DB_PORT}"
  if [[ "$FIREWALL_SCOPE" == "full" ]]; then
    echo "  PGADMIN_EDGE_ALLOWED_CIDRS=${PGADMIN_EDGE_ALLOWED_CIDRS}"
    echo "  PGADMIN_PORT=${PGADMIN_PORT}"
  else
    echo "  PGADMIN rules: disabled in api-only scope"
  fi
  echo "  STATE_FILE=${STATE_FILE}"
  print_residual_managed_rules_status
}

apply_policy() {
  if [[ "$DRY_RUN" -eq 0 ]]; then
    require_cmd ufw
    require_cmd iptables
    require_cmd ss
  fi

  show_policy
  remove_managed_ufw_rules

  local cidr
  if [[ "$FIREWALL_SCOPE" == "full" ]]; then
    for cidr in "${PGADMIN_CIDRS[@]}"; do
      run_cmd ufw allow from "$cidr" to any port "$PGADMIN_PORT" proto tcp comment "$RULE_COMMENT pgadmin"
    done
    run_cmd ufw deny "$PGADMIN_PORT"/tcp comment "$RULE_COMMENT pgadmin-default-deny"
  fi

  for cidr in "${API_CIDRS[@]}"; do
    run_cmd ufw allow from "$cidr" to any port "$API_PORT" proto tcp comment "$RULE_COMMENT api"
  done

  run_cmd ufw deny "$API_PORT"/tcp comment "$RULE_COMMENT api-default-deny"
  run_cmd ufw deny "$DB_PORT"/tcp comment "$RULE_COMMENT db-default-deny"

  ensure_docker_user_chain
  ensure_managed_chain
  remove_managed_docker_user_rules
  remove_managed_chain_rules
  flush_managed_chain

  # Keep managed policy as a single coherent jump + dedicated chain block.
  run_cmd iptables -I DOCKER-USER 1 -m comment --comment "$RULE_COMMENT jump" -j "$MANAGED_CHAIN"
  run_cmd iptables -A "$MANAGED_CHAIN" -m conntrack --ctstate RELATED,ESTABLISHED -m comment --comment "$RULE_COMMENT established" -j ACCEPT
  run_cmd iptables -A "$MANAGED_CHAIN" -i lo -m comment --comment "$RULE_COMMENT loopback" -j ACCEPT

  if [[ "$FIREWALL_SCOPE" == "full" ]]; then
    for cidr in "${PGADMIN_CIDRS[@]}"; do
      run_cmd iptables -A "$MANAGED_CHAIN" -p tcp -s "$cidr" --dport "$PGADMIN_PORT" -m comment --comment "$RULE_COMMENT pgadmin-allow" -j ACCEPT
    done
    run_cmd iptables -A "$MANAGED_CHAIN" -p tcp --dport "$PGADMIN_PORT" -m comment --comment "$RULE_COMMENT pgadmin-deny" -j DROP
  fi

  for cidr in "${API_CIDRS[@]}"; do
    run_cmd iptables -A "$MANAGED_CHAIN" -p tcp -s "$cidr" --dport "$API_PORT" -m comment --comment "$RULE_COMMENT api-allow" -j ACCEPT
  done
  run_cmd iptables -A "$MANAGED_CHAIN" -p tcp --dport "$API_PORT" -m comment --comment "$RULE_COMMENT api-deny" -j DROP
  run_cmd iptables -A "$MANAGED_CHAIN" -p tcp --dport "$DB_PORT" -m comment --comment "$RULE_COMMENT db-deny" -j DROP
  remove_legacy_port_artifacts

  write_state

  [[ "$DRY_RUN" -eq 1 ]] && return 0

  echo
  echo "=== ufw status verbose ==="
  ufw status verbose

  echo
  echo "=== iptables -S DOCKER-USER ==="
  iptables -S DOCKER-USER

  echo
  echo "=== iptables -S ${MANAGED_CHAIN} ==="
  iptables -S "$MANAGED_CHAIN"

  print_residual_managed_rules_status

  local residual_count
  residual_count="$(count_residual_managed_rules)"
  if [[ "$residual_count" -gt 0 ]]; then
    echo
    echo "ERROR: managed residual rules remain outside ${MANAGED_CHAIN} after apply; refusing success." >&2
    exit 1
  fi

  echo
  echo "=== listeners (ss -ltnp) for ports ${API_PORT}, ${DB_PORT}, ${PGADMIN_PORT}, 22 ==="
  ss -ltnp | awk -v api=":${API_PORT}" -v db=":${DB_PORT}" -v pga=":${PGADMIN_PORT}" 'NR==1 || index($4,api) || index($4,db) || index($4,pga) || index($4,":22")'
}

rollback_policy() {
  require_cmd iptables

  local has_ufw=0
  if has_cmd ufw; then
    has_ufw=1
  else
    warn "ufw not found; skipping managed UFW rollback cleanup"
  fi

  local has_state=0
  read_state && has_state=1 || true

  local managed_rules managed_chain_rules managed_ufw
  managed_rules="$(iptables -S DOCKER-USER 2>/dev/null | grep -- "${RULE_COMMENT}\|-j ${MANAGED_CHAIN}" || true)"
  managed_chain_rules="$(iptables -S "$MANAGED_CHAIN" 2>/dev/null | grep -- "${RULE_COMMENT}" || true)"
  if [[ "$has_ufw" -eq 1 ]]; then
    managed_ufw="$(ufw status numbered 2>/dev/null | grep -- "${RULE_COMMENT}" || true)"
  else
    managed_ufw=""
  fi

  if [[ "$has_state" -eq 0 && -z "$managed_rules" && -z "$managed_chain_rules" && -z "$managed_ufw" ]]; then
    echo "No managed firewall state or managed rules found; nothing to rollback."
    exit 0
  fi

  echo "Rolling back managed firewall rules"
  echo "  STATE_FILE=${STATE_FILE}"

  if [[ "$has_ufw" -eq 1 ]]; then
    remove_managed_ufw_rules
  fi
  ensure_docker_user_chain
  ensure_managed_chain
  remove_managed_docker_user_rules
  flush_managed_chain
  if ! rm -f "$STATE_FILE" 2>/dev/null; then
    warn "unable to remove state file ${STATE_FILE}; continuing rollback"
  fi
  echo "Rollback complete."
}

action="${1:-print}"
case "$action" in
  print|apply|rollback) ;;
  -h|--help)
    usage
    exit 0
    ;;
  *)
    echo "ERROR: unknown action '$action'" >&2
    usage >&2
    exit 1
    ;;
esac

validate_policy_inputs() {
  if has_cmd python3; then
    PYTHON_BIN="python3"
  elif has_cmd python; then
    PYTHON_BIN="python"
  else
    echo "ERROR: python3 or python is required for CIDR validation." >&2
    exit 1
  fi

  split_cidrs "$API_ALLOWED_CIDRS_RAW" API_CIDRS
  if [[ "${#API_CIDRS[@]}" -eq 0 ]]; then
    echo "ERROR: API_ALLOWED_CIDRS resolved to an empty list." >&2
    exit 1
  fi
  validate_cidr_list "API_ALLOWED_CIDRS" "${API_CIDRS[@]}"

  if [[ "$FIREWALL_SCOPE" == "full" ]]; then
    split_cidrs "$PGADMIN_ALLOWED_CIDRS_RAW" PGADMIN_CIDRS
    if [[ "${#PGADMIN_CIDRS[@]}" -eq 0 ]]; then
      echo "ERROR: PGADMIN_EDGE_ALLOWED_CIDRS resolved to an empty list in full scope." >&2
      exit 1
    fi
    validate_cidr_list "PGADMIN_EDGE_ALLOWED_CIDRS" "${PGADMIN_CIDRS[@]}"
  else
    PGADMIN_CIDRS=()
  fi

  if ! [[ "$API_PORT" =~ ^[0-9]+$ && "$DB_PORT" =~ ^[0-9]+$ && "$PGADMIN_PORT" =~ ^[0-9]+$ ]]; then
    echo "ERROR: API_PORT, DB_PORT, and PGADMIN_PORT must be numeric." >&2
    exit 1
  fi

  if [[ "$FIREWALL_SCOPE" != "api-only" && "$FIREWALL_SCOPE" != "full" ]]; then
    echo "ERROR: FIREWALL_SCOPE must be one of: api-only, full." >&2
    exit 1
  fi
}

case "$action" in
  print)
    validate_policy_inputs
    show_policy
    ;;
  apply)
    validate_policy_inputs
    apply_policy
    ;;
  rollback)
    rollback_policy
    ;;
esac
