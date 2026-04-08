"""Precheck required raw relations before invoking dbt commands."""

from __future__ import annotations

import os
import sys
from urllib.parse import urlparse

import psycopg2

from app.core.config import LOCAL_DEVELOPMENT_DB_NAME

STRICT_MISMATCH_ENV = "CHECK_RAW_RELATIONS_STRICT_MISMATCH"
EXIT_CONFIG_MISMATCH = 2

REQUIRED_RELATIONS: tuple[str, ...] = (
    "customers",
    "products",
    "orders",
    "order_items",
    "inventory_movements",
    "pipeline_runs",
)


def resolve_raw_schema(env: dict[str, str] | None = None) -> str:
    """Resolve raw schema used for required relation checks."""

    env_vars = env if env is not None else os.environ
    return env_vars.get("RAW_SCHEMA", "raw")


def build_required_relations(raw_schema: str) -> tuple[str, ...]:
    """Build fully-qualified relation names for precheck."""

    return tuple(f"{raw_schema}.{relation}" for relation in REQUIRED_RELATIONS)


def build_required_relations_sql(raw_schema: str) -> str:
    """Build SQL that reports missing required raw relations."""

    required_relations = build_required_relations(raw_schema)
    return (
        "WITH required(rel_name) AS (VALUES "
        + ", ".join(f"('{relation}')" for relation in required_relations)
        + ") "
        "SELECT COALESCE(string_agg(rel_name, ', '), '') "
        "FROM required "
        "WHERE to_regclass(rel_name) IS NULL;"
    )


def database_name_from_url(database_url: str | None) -> str | None:
    """Extract the database name from a Postgres URL path."""
    if not database_url:
        return None

    parsed = urlparse(database_url)
    path = parsed.path.lstrip("/")
    if not path:
        return None

    return path.split("/", 1)[0] or None


def resolve_target_database(
    env: dict[str, str] | None = None,
) -> tuple[str, str, str | None]:
    """Resolve target DB name and source with explicit precedence.

    Precedence:
      1) DB name parsed from DATABASE_URL
      2) PROJECT_DATABASE_NAME
      3) local compose default (northwind)
    """

    env_vars = env if env is not None else os.environ
    database_url = env_vars.get("DATABASE_URL")
    parsed_database = database_name_from_url(database_url)
    project_database_name = env_vars.get("PROJECT_DATABASE_NAME")

    mismatch_message: str | None = None
    if (
        parsed_database
        and project_database_name
        and parsed_database != project_database_name
    ):
        mismatch_message = (
            "DATABASE_URL database name "
            f"'{parsed_database}' differs from PROJECT_DATABASE_NAME "
            f"'{project_database_name}'. "
            "Using DATABASE_URL database name for precheck."
        )

    if parsed_database:
        return parsed_database, "DATABASE_URL", mismatch_message

    if project_database_name:
        return project_database_name, "PROJECT_DATABASE_NAME", mismatch_message

    return (
        LOCAL_DEVELOPMENT_DB_NAME,
        f"default:{LOCAL_DEVELOPMENT_DB_NAME}",
        mismatch_message,
    )


def _env_truthy(name: str, env: dict[str, str] | None = None) -> bool:
    env_vars = env if env is not None else os.environ
    return env_vars.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def print_selected_target(
    env: dict[str, str] | None = None,
) -> tuple[str, str, str | None]:
    target_database, source, mismatch_message = resolve_target_database(env=env)
    raw_schema = resolve_raw_schema(env=env)
    print(
        (
            "[check_raw_relations] selected precheck "
            f"database='{target_database}' source={source} "
            f"raw_schema='{raw_schema}'"
        ),
        file=sys.stderr,
    )
    return target_database, source, mismatch_message


def maybe_handle_mismatch(
    mismatch_message: str | None, env: dict[str, str] | None = None
) -> int:
    if not mismatch_message:
        return 0

    strict_mismatch = _env_truthy(STRICT_MISMATCH_ENV, env=env)
    strict_hint = (
        f"Set {STRICT_MISMATCH_ENV}=0 to warn only."
        if strict_mismatch
        else f"Set {STRICT_MISMATCH_ENV}=1 to fail on mismatch."
    )

    if strict_mismatch:
        print(
            f"[check_raw_relations][error] {mismatch_message} {strict_hint}",
            file=sys.stderr,
        )
        return EXIT_CONFIG_MISMATCH

    print(
        f"[check_raw_relations][warning] {mismatch_message} {strict_hint}",
        file=sys.stderr,
    )
    return 0


def _query_missing_relations_sql(
    *, target_database: str, sql: str, env: dict[str, str] | None = None
) -> str:
    env_vars = env if env is not None else os.environ

    database_url = env_vars.get("DATABASE_URL")
    if database_url:
        conn = psycopg2.connect(database_url)
    else:
        conn = psycopg2.connect(
            host=env_vars.get("PGHOST", "db"),
            port=env_vars.get("PGPORT", "5432"),
            user=env_vars.get("PGUSER", "postgres"),
            password=env_vars.get("PGPASSWORD", "postgres"),
            dbname=target_database,
        )

    with conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone()

    if not row or row[0] is None:
        return ""

    return str(row[0]).strip()


def main() -> int:
    print_only = "--print-target" in sys.argv[1:]
    raw_schema = resolve_raw_schema()
    sql = build_required_relations_sql(raw_schema)

    target_database, _source, mismatch_message = print_selected_target()
    mismatch_result = maybe_handle_mismatch(mismatch_message)
    if mismatch_result != 0:
        return mismatch_result
    if print_only:
        return 0

    missing_relations = _query_missing_relations_sql(
        target_database=target_database,
        sql=sql,
    )
    if not missing_relations:
        return 0

    print(
        f"ERROR: Missing required raw relations: {missing_relations}", file=sys.stderr
    )
    print(
        (
            "Run 'make dbt-bootstrap' (forces nightly with --allow-rerun) or run "
            "nightly with --allow-rerun to bootstrap extract/load before dbt "
            "commands."
        ),
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
