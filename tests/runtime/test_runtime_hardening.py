import asyncio
from types import SimpleNamespace

import pytest

from app.bootstrap.container import build_container, initialize_runtime_state
from app.lifecycle import runtime
from app.middleware.rate_limit import RedisRateLimitBackend


class _ConfiguredKeyStore:
    def has_configured_key_source(self) -> bool:
        return True


class _UnconfiguredKeyStore:
    def has_configured_key_source(self) -> bool:
        return False


class _DbEventuallyReady:
    def __init__(self, fail_attempts: int) -> None:
        self.fail_attempts = fail_attempts
        self.calls = 0

    def _get_pool(self):
        self.calls += 1
        if self.calls <= self.fail_attempts:
            raise RuntimeError("db boot unavailable")
        return object()

    def run_migrations(self):
        return None

    def check(self):
        return None




class _ReadyRedis:
    async def ping(self):
        return "PONG"


class _FailingRedis:
    async def ping(self):
        raise RuntimeError("redis unavailable")


class _DbAlwaysUnavailable:
    def _get_pool(self):
        raise RuntimeError("db boot unavailable")

    def run_migrations(self):
        return None

    def check(self):
        return None


def test_startup_retries_until_database_is_ready(monkeypatch):
    db = _DbEventuallyReady(fail_attempts=2)
    sleep_calls: list[int] = []

    monkeypatch.setattr(runtime, "api_key_store", lambda: _ConfiguredKeyStore())
    monkeypatch.setattr(runtime, "db", db)
    monkeypatch.setattr(runtime.settings, "migration_timeout_seconds", 10)
    monkeypatch.setattr(runtime.settings, "run_migrations_on_startup", False)
    monkeypatch.setattr(runtime.time, "time", lambda: 1000 + db.calls)
    monkeypatch.setattr(
        runtime.time, "sleep", lambda seconds: sleep_calls.append(seconds)
    )

    runtime.ensure_database_ready()

    assert db.calls == 3
    assert sleep_calls == [2, 2]


def test_startup_fails_when_database_stays_unavailable(monkeypatch):
    db = _DbAlwaysUnavailable()
    now = {"value": 0.0}

    def _time() -> float:
        return now["value"]

    def _sleep(seconds: int) -> None:
        now["value"] += seconds

    monkeypatch.setattr(runtime, "api_key_store", lambda: _ConfiguredKeyStore())
    monkeypatch.setattr(runtime, "db", db)
    monkeypatch.setattr(runtime.settings, "migration_timeout_seconds", 3)
    monkeypatch.setattr(runtime.settings, "run_migrations_on_startup", False)
    monkeypatch.setattr(runtime.time, "time", _time)
    monkeypatch.setattr(runtime.time, "sleep", _sleep)

    with pytest.raises(RuntimeError, match="db boot unavailable"):
        runtime.ensure_database_ready()


def test_startup_fails_fast_when_api_keys_unconfigured(monkeypatch):
    monkeypatch.setattr(runtime, "api_key_store", lambda: _UnconfiguredKeyStore())

    with pytest.raises(RuntimeError, match="At least one API key source"):
        runtime.ensure_database_ready()




def test_initialize_runtime_state_is_idempotent_for_single_container(monkeypatch):
    from app.core import dependencies as api_dependencies
    from app.db import db as runtime_db
    from app.middleware import limits as limits_module
    from app.runtime import main as app_main

    initialize_runtime_state(
        app_main.container,
        runtime_settings=app_main.settings,
        runtime_db=runtime_db,
        api_key_store=app_main.container.api_key_store,
        rate_limit_backend=app_main.container.rate_limit_backend,
    )
    initialize_runtime_state(
        app_main.container,
        runtime_settings=app_main.settings,
        runtime_db=runtime_db,
        api_key_store=app_main.container.api_key_store,
        rate_limit_backend=app_main.container.rate_limit_backend,
    )

    assert api_dependencies._api_key_store is app_main.container.api_key_store
    assert runtime._readiness_cache is app_main.container.readiness_cache
    assert runtime._rate_limit_backend is app_main.container.rate_limit_backend
    assert runtime.shutdown_event() is app_main.container.shutdown_event
    assert runtime.db is runtime_db
    assert limits_module.get_rate_limit_backend() is app_main.container.rate_limit_backend


def test_ensure_database_ready_uses_initialized_runtime_state(monkeypatch):
    from app.core import dependencies as api_dependencies
    from app.runtime import main as app_main

    class _ReadyDb:
        def _get_pool(self):
            return object()

        def run_migrations(self):
            return None

        def check(self):
            return None

    class _Store:
        def has_configured_key_source(self):
            return True

    settings_override = SimpleNamespace(
        migration_timeout_seconds=1,
        run_migrations_on_startup=False,
        mutation_audit_required=False,
    )

    original_runtime_settings = runtime.settings
    original_runtime_db = runtime.db
    original_api_key_store = api_dependencies._api_key_store
    try:
        initialize_runtime_state(
            app_main.container,
            runtime_settings=settings_override,
            runtime_db=_ReadyDb(),
            api_key_store=_Store(),
        )
        monkeypatch.setattr(runtime.time, "time", lambda: 1000)

        app_main.ensure_database_ready()

        assert runtime.settings is settings_override
        assert isinstance(runtime.db, _ReadyDb)
        assert isinstance(api_dependencies._api_key_store, _Store)
    finally:
        initialize_runtime_state(
            app_main.container,
            runtime_settings=original_runtime_settings,
            runtime_db=original_runtime_db,
            api_key_store=original_api_key_store,
        )

def test_readiness_marks_downstream_timeout_as_unhealthy(monkeypatch):
    runtime._shutdown_event = asyncio.Event()
    runtime._startup_state = "READY"

    class HealthyDb:
        def check(self):
            return None

    runtime._readiness_cache._snapshot = None
    runtime._shutdown_event = asyncio.Event()
    monkeypatch.setattr(runtime.settings, "readiness_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(
        runtime.settings, "readiness_downstream_endpoints", ["http://dep/ready"]
    )

    def _timeout(_component: str, _endpoint: str):
        raise TimeoutError("downstream timeout")

    response = runtime.readiness_payload(HealthyDb(), downstream_check=_timeout)

    assert response.status_code == 503
    body = response.body.decode("utf-8")
    assert '"status":"unhealthy"' in body
    assert '"component":"downstream_1"' in body


def test_redis_backend_initializes_when_configured(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://")

    container = build_container(Settings())

    assert isinstance(container.rate_limit_backend, RedisRateLimitBackend)


def test_graceful_shutdown_handles_repeated_restarts_and_partial_failures(monkeypatch):
    calls = {"metrics": 0, "tracing": 0, "db_close": 0}

    def _metrics_shutdown():
        calls["metrics"] += 1
        if calls["metrics"] == 1:
            raise RuntimeError("metrics flush timeout")

    def _tracing_shutdown():
        calls["tracing"] += 1
        if calls["tracing"] == 1:
            raise RuntimeError("tracing exporter timeout")

    class _Db:
        def close(self):
            calls["db_close"] += 1

    runtime._shutdown_event = asyncio.Event()
    runtime.set_shutdown_hooks(
        metrics_shutdown=_metrics_shutdown,
        tracing_shutdown=_tracing_shutdown,
    )
    monkeypatch.setattr(runtime, "db", _Db())

    asyncio.run(runtime.shutdown_app())
    assert runtime.shutdown_event().is_set()

    runtime._shutdown_event = asyncio.Event()
    asyncio.run(runtime.shutdown_app())

    assert calls["metrics"] == 2
    assert calls["tracing"] == 2
    assert calls["db_close"] == 2
    runtime.reset_runtime_hooks()


def test_readiness_payload_shape_regression(monkeypatch):
    runtime._shutdown_event = asyncio.Event()
    runtime._startup_state = "READY"

    class HealthyDb:
        def check(self):
            return None

    runtime._readiness_cache._snapshot = None
    runtime._shutdown_event = asyncio.Event()
    monkeypatch.setattr(runtime.settings, "readiness_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(runtime.settings, "readiness_downstream_endpoints", [])

    payload = runtime.readiness_payload(HealthyDb())

    assert isinstance(payload, dict)
    assert {
        "status",
        "state",
        "dependencies",
        "ready_at",
        "timestamp",
        "components",
    }.issubset(payload.keys())
    assert payload["status"] == "ready"
    assert payload["state"] == "READY"
    assert payload["dependencies"]["database"]["status"] == "ok"
    assert payload["components"] == [
        {"component": "database", "status": "ok", "reason": "database_ok"}
    ]


def test_non_local_requires_idempotency_controls_enabled():
    class _Config:
        migration_timeout_seconds = 10
        rate_limit_window_seconds = 30
        readiness_downstream_timeout_seconds = 2
        mutation_audit_required = False
        mutation_audit_enabled = True
        env = "staging"
        idempotency_enabled = False
        idempotency_enforce = True

    with pytest.raises(RuntimeError, match="IDEMPOTENCY_ENABLED"):
        runtime.validate_operational_invariants(_Config())


def test_non_local_requires_idempotency_enforcement_enabled():
    class _Config:
        migration_timeout_seconds = 10
        rate_limit_window_seconds = 30
        readiness_downstream_timeout_seconds = 2
        mutation_audit_required = False
        mutation_audit_enabled = True
        env = "production"
        idempotency_enabled = True
        idempotency_enforce = False

    with pytest.raises(RuntimeError, match="IDEMPOTENCY_ENFORCE"):
        runtime.validate_operational_invariants(_Config())


def test_transport_invariants_require_https_in_production():
    class _Config:
        env = "production"
        trusted_proxy_enabled = False
        trusted_proxy_sources = []
        transport_require_trusted_proxy_sources = False
        transport_enforce_https = False
        transport_hsts_enabled = True
        transport_hsts_waived = False

    with pytest.raises(RuntimeError, match="TRANSPORT_ENFORCE_HTTPS"):
        runtime.validate_transport_invariants(_Config())


def test_transport_invariants_require_hsts_in_non_local_unless_waived():
    class _Config:
        env = "staging"
        trusted_proxy_enabled = False
        trusted_proxy_sources = []
        transport_require_trusted_proxy_sources = False
        transport_enforce_https = True
        transport_hsts_enabled = False
        transport_hsts_waived = False

    with pytest.raises(RuntimeError, match="TRANSPORT_HSTS_ENABLED"):
        runtime.validate_transport_invariants(_Config())


class _RedisProbeBackend:
    def __init__(self, healthy: bool, reason: str) -> None:
        self._healthy = healthy
        self._reason = reason

    async def health_probe(self):
        return self._healthy, self._reason


def test_readiness_reports_unhealthy_when_redis_rate_limit_probe_fails(monkeypatch):
    runtime._readiness_cache._snapshot = None
    runtime._shutdown_event = asyncio.Event()
    runtime._startup_state = "READY"

    class HealthyDb:
        def check(self):
            return None

    monkeypatch.setattr(runtime.settings, "readiness_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(runtime.settings, "readiness_downstream_endpoints", [])
    monkeypatch.setattr(runtime.settings, "rate_limit_backend", "redis")
    monkeypatch.setattr(runtime.settings, "readiness_allow_rate_limit_redis_degraded", False)

    response = runtime.readiness_payload(
        HealthyDb(),
        rate_limit_backend=_RedisProbeBackend(False, "redis_unavailable"),
    )

    assert response.status_code == 503
    body = response.body.decode("utf-8")
    assert '"component":"rate_limit_redis"' in body
    assert '"status":"unhealthy"' in body
    assert '"reason":"redis_unavailable"' in body


def test_readiness_reports_degraded_when_redis_failures_are_allowed(monkeypatch):
    runtime._readiness_cache._snapshot = None
    runtime._shutdown_event = asyncio.Event()
    runtime._startup_state = "READY"

    class HealthyDb:
        def check(self):
            return None

    monkeypatch.setattr(runtime.settings, "readiness_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(runtime.settings, "readiness_downstream_endpoints", [])
    monkeypatch.setattr(runtime.settings, "rate_limit_backend", "redis")
    monkeypatch.setattr(runtime.settings, "readiness_allow_rate_limit_redis_degraded", True)

    payload = runtime.readiness_payload(
        HealthyDb(),
        rate_limit_backend=_RedisProbeBackend(False, "redis_unavailable"),
    )

    assert payload["status"] == "ready"
    redis_component = next(c for c in payload["components"] if c["component"] == "rate_limit_redis")
    assert redis_component["status"] == "degraded"
    assert redis_component["reason"] == "redis_unavailable"


def test_async_readiness_reports_ready_when_redis_probe_succeeds(monkeypatch):
    runtime._readiness_cache._snapshot = None
    runtime._shutdown_event = asyncio.Event()
    runtime._startup_state = "READY"

    class HealthyDb:
        def check(self):
            return None

    class HealthyRedisBackend:
        async def health_probe(self):
            return True, "redis_ping_ok"

    monkeypatch.setattr(runtime.settings, "readiness_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(runtime.settings, "readiness_downstream_endpoints", [])
    monkeypatch.setattr(runtime.settings, "rate_limit_backend", "redis")
    monkeypatch.setattr(runtime.settings, "readiness_allow_rate_limit_redis_degraded", False)

    payload = asyncio.run(
        runtime.readiness_payload_async(
            HealthyDb(),
            rate_limit_backend=HealthyRedisBackend(),
        )
    )

    assert payload["status"] == "ready"
    redis_component = next(c for c in payload["components"] if c["component"] == "rate_limit_redis")
    assert redis_component["status"] == "ok"
    assert redis_component["reason"] == "redis_ping_ok"
