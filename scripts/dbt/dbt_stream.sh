#!/usr/bin/env bash
# Use env to locate bash on PATH so the script works across environments where bash may live in different absolute paths.
# NOTE: Keep this file with LF endings; .gitattributes enforces eol=lf for *.sh.

set -euo pipefail
# -e: exit immediately if a command returns non-zero (unless in a tested conditional).
# -u: treat use of unset variables as an error.
# -o pipefail: make a pipeline fail if any command in it fails.

if [ "$#" -eq 0 ]; then
  # "$#" is the number of positional arguments passed to this script.
  # If no dbt args were provided, print usage to stderr and fail fast.
  echo "Usage: scripts/dbt/dbt_stream.sh <dbt args>" >&2
  exit 1
fi

mkdir -p "${DBT_LOG_PATH:-/tmp/app/dbt_logs}"

if ! command -v dbt >/dev/null 2>&1; then
  # command -v dbt checks whether the dbt executable is discoverable on PATH.
  # >/dev/null 2>&1 suppresses stdout/stderr because we only care about success/failure.
  # The leading ! inverts the check so this block runs when dbt is missing.
  echo "ERROR: dbt binary not found on PATH" >&2
  # 127 is the conventional shell exit code for "command not found".
  exit 127
fi

if command -v stdbuf >/dev/null 2>&1; then
  # If stdbuf exists, force line-buffering for stdout (-oL) and stderr (-eL).
  # This reduces delayed log flushes so output appears in near real time in docker logs.
  # exec replaces the current shell with the dbt process, so dbt's exit code becomes this script's exit code.
  exec stdbuf -oL -eL dbt "$@"
fi

echo "WARN: stdbuf not available; running dbt without forced line buffering" >&2
# Fallback path when stdbuf is unavailable (common in minimal images).
# exec again preserves direct signal handling and exact dbt exit status propagation.
exec dbt "$@"
