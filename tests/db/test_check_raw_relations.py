from __future__ import annotations

import scripts.pipeline.check_raw_relations as check_raw


def test_resolve_target_database_prefers_database_url_name() -> None:
    database, source, mismatch = check_raw.resolve_target_database(
        {
            "DATABASE_URL": "postgresql://postgres:postgres@db:5432/northwind",
            "PROJECT_DATABASE_NAME": "ignored_db",
        }
    )

    assert database == "northwind"
    assert source == "DATABASE_URL"
    assert mismatch is not None


def test_resolve_target_database_uses_project_database_name_when_url_missing() -> None:
    database, source, mismatch = check_raw.resolve_target_database(
        {"PROJECT_DATABASE_NAME": "project_db"}
    )

    assert database == "project_db"
    assert source == "PROJECT_DATABASE_NAME"
    assert mismatch is None


def test_resolve_target_database_falls_back_to_local_default() -> None:
    database, source, mismatch = check_raw.resolve_target_database({})

    assert database == "northwind"
    assert source == "default:northwind"
    assert mismatch is None


def test_resolve_target_database_detects_database_name_mismatch() -> None:
    database, source, mismatch = check_raw.resolve_target_database(
        {
            "DATABASE_URL": "postgresql://postgres:postgres@db:5432/northwind",
            "PROJECT_DATABASE_NAME": "template_db",
        }
    )

    assert database == "northwind"
    assert source == "DATABASE_URL"
    assert mismatch == (
        "DATABASE_URL database name 'northwind' differs from PROJECT_DATABASE_NAME "
        "'template_db'. Using DATABASE_URL database name for precheck."
    )


def test_resolve_raw_schema_defaults_to_raw() -> None:
    assert check_raw.resolve_raw_schema({}) == "raw"


def test_resolve_raw_schema_uses_env_override() -> None:
    assert check_raw.resolve_raw_schema({"RAW_SCHEMA": "raw_custom"}) == "raw_custom"


def test_build_required_relations_uses_default_schema() -> None:
    assert check_raw.build_required_relations("raw") == (
        "raw.customers",
        "raw.products",
        "raw.orders",
        "raw.order_items",
        "raw.inventory_movements",
        "raw.pipeline_runs",
    )


def test_build_required_relations_uses_custom_schema() -> None:
    assert check_raw.build_required_relations("raw_custom") == (
        "raw_custom.customers",
        "raw_custom.products",
        "raw_custom.orders",
        "raw_custom.order_items",
        "raw_custom.inventory_movements",
        "raw_custom.pipeline_runs",
    )


def test_build_required_relations_sql_uses_custom_schema() -> None:
    sql = check_raw.build_required_relations_sql("raw_custom")

    assert "('raw_custom.customers')" in sql
    assert "('raw_custom.products')" in sql
    assert "('raw_custom.orders')" in sql
    assert "('raw_custom.order_items')" in sql
    assert "('raw_custom.inventory_movements')" in sql
    assert "('raw_custom.pipeline_runs')" in sql
    assert "('raw.customers')" not in sql


class _FakeCursor:
    def __init__(self, value: str | None) -> None:
        self._value = value
        self.executed_sql: str | None = None

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def execute(self, sql: str) -> None:
        self.executed_sql = sql

    def fetchone(self) -> tuple[str | None]:
        return (self._value,)


class _FakeConnection:
    def __init__(self, value: str | None) -> None:
        self.cursor_obj = _FakeCursor(value)

    def __enter__(self) -> "_FakeConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def cursor(self) -> _FakeCursor:
        return self.cursor_obj


def test_query_missing_relations_sql_uses_database_url(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_connect(*args, **kwargs):
        captured['args'] = args
        captured['kwargs'] = kwargs
        return _FakeConnection('raw.orders')

    monkeypatch.setattr(check_raw.psycopg2, 'connect', fake_connect)

    result = check_raw._query_missing_relations_sql(
        target_database='northwind',
        sql='SELECT 1',
        env={'DATABASE_URL': 'postgresql://u:p@db:5432/northwind'},
    )

    assert result == 'raw.orders'
    assert captured['args'] == ('postgresql://u:p@db:5432/northwind',)
    assert captured['kwargs'] == {}


def test_query_missing_relations_sql_uses_pg_env_fallback(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_connect(*args, **kwargs):
        captured['args'] = args
        captured['kwargs'] = kwargs
        return _FakeConnection('')

    monkeypatch.setattr(check_raw.psycopg2, 'connect', fake_connect)

    result = check_raw._query_missing_relations_sql(
        target_database='northwind',
        sql='SELECT 1',
        env={
            'PGHOST': 'db-host',
            'PGPORT': '5544',
            'PGUSER': 'etl',
            'PGPASSWORD': 'secret',
        },
    )

    assert result == ''
    assert captured['args'] == ()
    assert captured['kwargs'] == {
        'host': 'db-host',
        'port': '5544',
        'user': 'etl',
        'password': 'secret',
        'dbname': 'northwind',
    }
