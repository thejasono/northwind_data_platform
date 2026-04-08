#!/usr/bin/env bash

if [[ -n "${NORTHWIND_SHELL_COMMON_SH:-}" ]]; then
  return 0
fi
NORTHWIND_SHELL_COMMON_SH=1

log_ts() {
  date -u +"%Y-%m-%dT%H:%M:%SZ"
}

log() {
  local level="$1"
  shift
  printf '[%s] [%s] %s\n' "$(log_ts)" "$level" "$*"
}

log_info() {
  log INFO "$@"
}

log_warn() {
  log WARN "$@" >&2
}

log_error() {
  log ERROR "$@" >&2
}

die() {
  log_error "$@"
  exit 1
}

require_cmd() {
  local cmd="${1:-}"
  [[ -z "$cmd" ]] && die "require_cmd expects a command name argument"
  command -v "$cmd" >/dev/null 2>&1 || die "required command not found: $cmd"
}

usage_error() {
  local msg="$1"
  local usage_fn="${2:-}"
  [[ -n "$msg" ]] && log_error "$msg"
  if [[ -n "$usage_fn" ]] && declare -F "$usage_fn" >/dev/null 2>&1; then
    "$usage_fn" >&2
  fi
  exit 2
}
