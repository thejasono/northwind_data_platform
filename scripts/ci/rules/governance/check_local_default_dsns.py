#!/usr/bin/env python3
"""Fail CI when local default DSNs drift across checked-in config entrypoints."""

from __future__ import annotations

from pathlib import Path
import sys


EXPECTED_LOCAL_DSN = "postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/northwind"
EXPECTED_COMPOSE_DSN = "postgresql://postgres:${POSTGRES_PASSWORD:-local-dev-postgres-password}@db:5432/${PROJECT_DATABASE_NAME:-northwind}"
EXPECTED_DEFAULTS: dict[Path, tuple[str, ...]] = {
    Path("alembic.ini"): (f"sqlalchemy.url = {EXPECTED_LOCAL_DSN}",),
    Path(".env.local"): (
        "PROJECT_DATABASE_NAME=northwind",
        "POSTGRES_DB=northwind",
        "POSTGRES_PASSWORD=local-dev-postgres-password",
        f"DATABASE_URL={EXPECTED_LOCAL_DSN}",
        "DB_PASSWORD=local-dev-postgres-password",
        "DB_NAME=northwind",
    ),
    Path(".env.example"): (
        "PROJECT_DATABASE_NAME=northwind",
        "POSTGRES_DB=northwind",
        "POSTGRES_PASSWORD=local-dev-postgres-password",
        f"DATABASE_URL={EXPECTED_LOCAL_DSN}",
        "DB_PASSWORD=local-dev-postgres-password",
        "DB_NAME=northwind",
    ),
    Path("docker-compose.yaml"): (
        "POSTGRES_DB: ${PROJECT_DATABASE_NAME:-northwind}",
        "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-local-dev-postgres-password}",
        f"DATABASE_URL: {EXPECTED_COMPOSE_DSN}",
    ),
    Path("Makefile"): (
        "POSTGRES_PASSWORD ?= local-dev-postgres-password",
        "PROJECT_DATABASE_NAME ?= northwind",
        "DATABASE_URL ?= postgresql://postgres:$(POSTGRES_PASSWORD)@db:5432/$(PROJECT_DATABASE_NAME)",
    ),
    Path("app/core/config.py"): (
        'LOCAL_DEVELOPMENT_DB_HOST = "127.0.0.1"',
        "LOCAL_DEVELOPMENT_DB_PORT = 55432",
        'LOCAL_DEVELOPMENT_DB_USER = "postgres"',
        'LOCAL_DEVELOPMENT_DB_PASSWORD = "local-dev-postgres-password"',
        'LOCAL_DEVELOPMENT_DB_NAME = "northwind"',
        'project_database_name: str = Field(LOCAL_DEVELOPMENT_DB_NAME, env="PROJECT_DATABASE_NAME")',
        'f"{LOCAL_DEVELOPMENT_DB_USER}:{LOCAL_DEVELOPMENT_DB_PASSWORD}"',
        'f"@{LOCAL_DEVELOPMENT_DB_HOST}:{LOCAL_DEVELOPMENT_DB_PORT}/{database_name}"',
    ),
}


def main() -> int:
    errors: list[str] = []

    for path, expected_tokens in EXPECTED_DEFAULTS.items():
        if not path.exists():
            errors.append(f"missing required file: {path}")
            continue
        content = path.read_text(encoding="utf-8")
        for token in expected_tokens:
            if token not in content:
                errors.append(f"{path} is missing expected local default token: {token}")

    if errors:
        print("Local default DSN guard failed:", file=sys.stderr)
        for error in errors:
            print(f" - {error}", file=sys.stderr)
        return 1

    print("Local default DSN guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
