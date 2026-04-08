import asyncio

from app.core.config import Settings
from app.middleware.rate_limit import (
    MemoryRateLimitBackend,
    RedisRateLimitBackend,
    build_redis_key,
    create_rate_limit_backend,
    resolve_tier_and_limit,
)


class FakeRedis:
    def __init__(self, *, ping_response="PONG", ping_error: Exception | None = None):
        self.calls = []
        self._counts = {}
        self._ping_response = ping_response
        self._ping_error = ping_error

    async def ping(self):
        if self._ping_error is not None:
            raise self._ping_error
        return self._ping_response

    async def eval(self, script, numkeys, key, max_requests, ttl_ms):
        self.calls.append(
            {
                "script": script,
                "numkeys": numkeys,
                "key": key,
                "max_requests": max_requests,
                "ttl_ms": ttl_ms,
            }
        )
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        allowed = 1 if count <= int(max_requests) else 0
        return [allowed, int(ttl_ms)]


def run(coro):
    return asyncio.run(coro)


def test_backend_selection_uses_memory_by_default():
    settings = Settings()
    backend = create_rate_limit_backend(settings)
    assert isinstance(backend, MemoryRateLimitBackend)


def test_backend_selection_uses_redis_when_client_provided():
    settings = Settings(env="local", rate_limit_backend="redis", rate_limit_redis_dsn="redis://localhost:6379/0")
    backend = create_rate_limit_backend(settings, redis_client=FakeRedis())
    assert isinstance(backend, RedisRateLimitBackend)


def test_backend_selection_requires_redis_dsn_when_redis_selected():
    import pytest

    with pytest.raises(Exception):
        Settings(env="local", rate_limit_backend="redis", rate_limit_redis_dsn=None)


def test_memory_backend_contract_allow_then_deny_per_window():
    backend = MemoryRateLimitBackend(
        max_requests=2,
        window_seconds=10,
        identifier_ttl_seconds=60,
        max_identifiers=100,
    )

    assert run(backend.check("id-1", now=0)).allowed is True
    assert run(backend.check("id-1", now=1)).allowed is True
    denied = run(backend.check("id-1", now=2))
    assert denied.allowed is False
    assert denied.retry_after_seconds > 0

    assert run(backend.check("id-2", now=2)).allowed is True
    assert run(backend.check("id-1", now=11)).allowed is True


def test_redis_backend_contract_allow_then_deny_per_window():
    fake = FakeRedis()
    backend = RedisRateLimitBackend(
        redis_client=fake,
        max_requests=2,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rate_limit",
    )

    assert run(backend.check("id-1", now=1)).allowed is True
    assert run(backend.check("id-1", now=2)).allowed is True
    denied = run(backend.check("id-1", now=3))
    assert denied.allowed is False
    assert denied.retry_after_seconds == 30


def test_redis_key_format_is_stable_and_hashed():
    key1 = build_redis_key(
        prefix="rl",
        identifier="customer@example.com",
        window_seconds=30,
        now=89,
    )
    key2 = build_redis_key(
        prefix="rl",
        identifier="customer@example.com",
        window_seconds=30,
        now=89,
    )
    assert key1 == key2
    assert "customer@example.com" not in key1
    assert key1.startswith("rl:v1:30:2:")


def test_redis_backend_sets_expected_ttl_ms():
    fake = FakeRedis()
    backend = RedisRateLimitBackend(
        redis_client=fake,
        max_requests=10,
        window_seconds=30,
        ttl_seconds=45,
        key_prefix="rl",
    )

    run(backend.check("id-ttl", now=1))

    assert fake.calls[0]["ttl_ms"] == 45000
    assert fake.calls[0]["numkeys"] == 1


def test_resolve_tier_and_limit_prefers_route_then_role():
    settings = Settings(
        rate_limit_route_tiers={"GET /api/v1/orders": "analytics"},
        rate_limit_role_tiers={"admin": "internal"},
    )

    tier_name, tier_limit = resolve_tier_and_limit(
        "GET", "/api/v1/orders", "admin", settings
    )

    assert tier_name == "analytics"
    assert tier_limit == settings.rate_limit_analytics_tier_max_requests


def test_memory_backend_supports_tier_specific_limit_override():
    backend = MemoryRateLimitBackend(
        max_requests=10,
        window_seconds=30,
        identifier_ttl_seconds=60,
        max_identifiers=100,
    )

    assert (
        run(backend.check("tiered", now=0, max_requests=2, tier="write")).allowed
        is True
    )
    assert (
        run(backend.check("tiered", now=1, max_requests=2, tier="write")).allowed
        is True
    )
    denied = run(backend.check("tiered", now=2, max_requests=2, tier="write"))

    assert denied.allowed is False
    assert denied.retry_after_seconds > 0


def test_redis_health_probe_reports_healthy():
    backend = RedisRateLimitBackend(
        redis_client=FakeRedis(ping_response="PONG"),
        max_requests=2,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rate_limit",
    )

    healthy, reason = run(backend.health_probe())

    assert healthy is True
    assert reason == "redis_ping_ok"


def test_redis_health_probe_reports_unavailable():
    backend = RedisRateLimitBackend(
        redis_client=FakeRedis(ping_error=RuntimeError("redis down")),
        max_requests=2,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rate_limit",
    )

    healthy, reason = run(backend.health_probe())

    assert healthy is False
    assert reason == "redis_ping_failed"
