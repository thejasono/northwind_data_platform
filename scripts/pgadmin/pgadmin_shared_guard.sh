#!/usr/bin/env sh
set -eu

if [ "${PGADMIN_SHARED_MODE:-false}" != "true" ]; then
  exit 0
fi

if [ -z "${PGADMIN_DEFAULT_EMAIL:-}" ] || [ -z "${PGADMIN_DEFAULT_PASSWORD:-}" ]; then
  echo "[pgadmin-guard] PGADMIN_DEFAULT_EMAIL and PGADMIN_DEFAULT_PASSWORD are required in shared mode." >&2
  exit 1
fi

case "${PGADMIN_DEFAULT_EMAIL}" in
  pgadmin4@pgadmin.org|admin@example.com)
    echo "[pgadmin-guard] Refusing default/demo PGADMIN_DEFAULT_EMAIL in shared mode." >&2
    exit 1
    ;;
esac

case "${PGADMIN_DEFAULT_PASSWORD}" in
  postgres|password|admin|changeme|change-me|local-dev-pgadmin-password|local)
    echo "[pgadmin-guard] Refusing weak/default PGADMIN_DEFAULT_PASSWORD in shared mode." >&2
    exit 1
    ;;
esac

if [ "${PGADMIN_CONFIG_SESSION_COOKIE_SECURE:-False}" != "True" ]; then
  echo "[pgadmin-guard] PGADMIN_CONFIG_SESSION_COOKIE_SECURE must be True in shared mode." >&2
  exit 1
fi

echo "[pgadmin-guard] Shared mode checks passed."
