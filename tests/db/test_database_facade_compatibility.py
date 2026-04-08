from app.db import PostgresDatabase


def test_default_and_custom_retry_settings(seeded_app_db):
    default = PostgresDatabase(seeded_app_db, raw_schema="raw", analytics_schema="analytics")
    assert default.max_retries == 3
    assert default.retry_backoff_seconds == 0.1
    assert default.circuit_breaker_threshold == 5
    assert default.circuit_breaker_reset_seconds == 30
    assert default.healthcheck_cache_ttl_seconds == 5

    custom = PostgresDatabase(
        seeded_app_db,
        raw_schema="raw",
        analytics_schema="analytics",
        max_retries=7,
        retry_backoff_seconds=0.25,
        circuit_breaker_threshold=4,
        circuit_breaker_reset_seconds=12,
        healthcheck_cache_ttl_seconds=1.5,
    )
    assert custom.max_retries == 7
    assert custom.retry_backoff_seconds == 0.25
    assert custom.circuit_breaker_threshold == 4
    assert custom.circuit_breaker_reset_seconds == 12
    assert custom.healthcheck_cache_ttl_seconds == 1.5



def test_core_lifecycle_compatibility_via_getattr(seeded_app_db):
    db_instance = PostgresDatabase(seeded_app_db, raw_schema="raw", analytics_schema="analytics")
    calls = []

    db_instance.core.check = lambda: calls.append(("check", None))
    db_instance.core.run_migrations = lambda *, config_path=None: calls.append(("run_migrations", config_path))
    db_instance.core.close = lambda: calls.append(("close", None))

    db_instance.check()
    db_instance.run_migrations(config_path="alembic.ini")
    db_instance.close()

    assert calls == [
        ("check", None),
        ("run_migrations", "alembic.ini"),
        ("close", None),
    ]

    for method_name in {
        "_get_pool",
        "connection",
        "_execute_with_retry",
        "check",
        "run_migrations",
        "close",
    }:
        assert method_name not in PostgresDatabase.__dict__
        assert callable(getattr(db_instance, method_name))
