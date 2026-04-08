#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

require_cmd mktemp
require_cmd sed
require_cmd diff
if ! command -v pip-compile >/dev/null 2>&1; then
  die "pip-compile is required but not installed. Install pip-tools in your environment (example: python -m pip install pip-tools)."
fi

tmp_lock="$(mktemp)"
normalized_tmp="$(mktemp)"
normalized_current="$(mktemp)"
cleanup() {
  rm -f "$tmp_lock" "$normalized_tmp" "$normalized_current"
}
trap cleanup EXIT

pip-compile \
  --quiet \
  --allow-unsafe \
  --generate-hashes \
  --output-file "$tmp_lock" \
  requirements.txt

sed -E 's@(--output-file=)[^ ]+@\1requirements.lock@' "$tmp_lock" > "$normalized_tmp"
sed -E 's@(--output-file=)[^ ]+@\1requirements.lock@' requirements.lock > "$normalized_current"

if ! diff -u "$normalized_current" "$normalized_tmp"; then
  die "requirements.lock is out of date. Run make lock-generate (or scripts/ci/bin/generate_requirements_lock.sh) and commit the result."
fi

log_info "requirements.lock matches requirements.txt"
