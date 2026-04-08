#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/shell/common.sh
source "${SCRIPT_DIR}/../lib/shell/common.sh"

if ! command -v pip-compile >/dev/null 2>&1; then
  die "pip-compile is required but not installed. Install pip-tools in your environment (example: python -m pip install pip-tools)."
fi

pip-compile \
  --allow-unsafe \
  --generate-hashes \
  --output-file requirements.lock \
  requirements.txt

log_info "Generated requirements.lock from requirements.txt"
