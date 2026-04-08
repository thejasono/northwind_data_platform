#!/bin/sh
set -eu

env_file="${TMPDIR:-/tmp}/pgadmin_tls_preflight_env.$$"
trap 'rm -f "$env_file"' EXIT

preflight_py="/workspace/scripts/pgadmin/pgadmin_tls_preflight.py"
if [ ! -f "$preflight_py" ]; then
  script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
  preflight_py="$script_dir/pgadmin_tls_preflight.py"
fi

python3 "$preflight_py" --workdir "${PGADMIN_TLS_WORKDIR:-/workspace}" --env-out "$env_file"

# shellcheck disable=SC1090
. "$env_file"
