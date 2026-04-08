#!/usr/bin/env bash
# CI guard: enforce a single canonical PR template filename.
#
# Purpose:
# - Detect simultaneous presence of the lowercase and uppercase template paths.
# - Prevent cross-platform ambiguity where case-insensitive filesystems may hide
#   conflicts that case-sensitive CI runners still observe.
#
# Behavior:
# - Fails with exit 1 when both files exist.
# - Passes only when at most one template path is present.
#
# Scope:
# - Validation-only check; this script does not modify repository files.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"
# -e: fail immediately on command errors.
# -u: fail on unset variables.
# -o pipefail: fail if any command in a pipeline fails.

# GitHub recognizes .github/pull_request_template.md.
# A second file with different casing can behave inconsistently across OS/filesystems.
lower=".github/pull_request_template.md"
upper=".github/PULL_REQUEST_TEMPLATE.md"

# If both exist simultaneously, fail and ask for canonical lowercase file only.
if [[ -f "$lower" && -f "$upper" ]]; then
  echo "Duplicate pull request templates detected:"
  echo " - $lower"
  echo " - $upper"
  echo "Keep only $lower."
  exit 1
fi

echo "PR template filename check passed."
