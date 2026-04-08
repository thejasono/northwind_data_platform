#!/usr/bin/env bash
# CI guard: validate required PR review metadata and risk attestations.
#
# Purpose:
# - Enforce minimum review evidence in PR bodies before merge.
# - Require explicit code-path coverage, risk classification, and rollback detail.
# - Ensure key checklist attestations are affirmatively checked ([x]).
#
# Behavior:
# - Reads one markdown file (PR body) provided as the first CLI argument.
# - Runs regex-based checks for required sections/fields/checkbox labels.
# - Prints targeted failure messages and exits 1 when requirements are missing.
# - Exits 2 on incorrect invocation (missing PR body path).
#
# Scope:
# - Validation-only script; it does not edit files or call remote services.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"
# -e: stop on command failures.
# -u: stop on unset variables.
# -o pipefail: propagate failures inside pipelines.

# Expected first argument: path to a file containing PR body markdown.
PR_BODY_FILE="${1:-}"
if [[ -z "$PR_BODY_FILE" || ! -f "$PR_BODY_FILE" ]]; then
  echo "Usage: $0 <pr_body_file>" >&2
  exit 2
fi

# Load body once; checks below are all regex scans against this variable.
body="$(cat "$PR_BODY_FILE")"

# Non-zero flag means one or more required fields were missing.
missing=0

# Generic helper: require at least one regex match in PR body.
# Arguments:
#   $1 -> extended regex pattern
#   $2 -> human-readable failure description
require_pattern() {
  local pattern="$1"
  local message="$2"
  if ! printf '%s' "$body" | grep -Eiq "$pattern"; then
    echo "Missing required PR field: $message" >&2
    missing=1
  fi
}

# Helper for checklist attestations where the checkbox must be checked ([x] or [X]).
# It supports bullet variants '-' or '*' and flexible spacing.
require_checked_box() {
  local label="$1"
  if ! printf '%s' "$body" | grep -Eiq -- "^[[:space:]]*[-*][[:space:]]*\[[[:space:]]*[xX][[:space:]]*\][[:space:]]*$label[[:space:]]*$"; then
    echo "Missing required checked checkbox: $label" >&2
    missing=1
  fi
}

# Required markdown section headers (trailing colon optional).
require_pattern "^[[:space:]]*##[[:space:]]*Reviewed[[:space:]]+code[[:space:]]+paths[[:space:]]*:?[[:space:]]*$" "Reviewed code paths section"
require_pattern "^[[:space:]]*##[[:space:]]*Risk[[:space:]]+and[[:space:]]+rollback[[:space:]]*:?[[:space:]]*$" "Risk and rollback section"

# Code-path fields require either:
# - a path-like value containing '/', or
# - an explicit N/A marker.
PATH_OR_NA='(.*/.*|[[:space:]]*(n/?a|none|not[[:space:]]+applicable)[[:space:]]*)'
require_pattern "Ingestion correctness:[[:space:]]*$PATH_OR_NA" "Ingestion correctness code path"
require_pattern "Transformation determinism/idempotency:[[:space:]]*$PATH_OR_NA" "Transformation determinism/idempotency code path"
require_pattern "Schema evolution/backward compatibility:[[:space:]]*$PATH_OR_NA" "Schema evolution/backward compatibility code path"
require_pattern "Observability \(logs/metrics/alerting\):[[:space:]]*$PATH_OR_NA" "Observability code path"
require_pattern "Failure recovery/rerun safety:[[:space:]]*$PATH_OR_NA" "Failure recovery/rerun safety code path"
require_pattern "Security/compliance \(secrets/PII\):[[:space:]]*$PATH_OR_NA" "Security/compliance code path"

# Risk classification must include an explicit Low/Medium/High value.
require_pattern "Risk classification \([[:space:]]*Low[[:space:]]*/[[:space:]]*Medium[[:space:]]*/[[:space:]]*High[[:space:]]*\):[[:space:]]*(Low|Medium|High)[[:space:]]*$" "Risk classification"

# Rollback plan must be non-empty and cannot be TODO/TBD/N/A placeholder text.
if ! printf '%s' "$body" | grep -Eiq "Rollback plan:[[:space:]]*.+" || printf '%s' "$body" | grep -Eiq "Rollback plan:[[:space:]]*(TODO|TBD|N/A)?[[:space:]]*$"; then
  echo "Missing required PR field: Rollback plan" >&2
  missing=1
fi

# Mandatory checked checklist attestations.
require_checked_box "Ingestion correctness reviewed \(nulls, duplicates, late-arriving data\)"
require_checked_box "Transformation determinism/idempotency reviewed"
require_checked_box "Schema evolution/backward compatibility reviewed"
require_checked_box "Observability reviewed \(logs, metrics, alerting\)"
require_checked_box "Failure recovery and rerun safety reviewed"
require_checked_box "Security/compliance reviewed \(secret usage, PII handling\)"
require_checked_box "Relevant code paths linked above"
require_checked_box "Risk classification provided"
require_checked_box "Rollback plan provided"

if [[ "$missing" -ne 0 ]]; then
  echo "PR review metadata validation failed." >&2
  exit 1
fi

echo "PR review metadata validation passed."
