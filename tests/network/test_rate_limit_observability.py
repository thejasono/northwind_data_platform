import asyncio

from app.core.config import Settings
from app.middleware.rate_limit.backends import RedisRateLimitBackend
from app.middleware.rate_limit.factory import create_rate_limit_backend


class _Counter:
    def __init__(self):
        self.calls = []

    def add(self, value, attributes=None):
        self.calls.append((value, attributes or {}))


class _DenyRedis:
    async def eval(self, *_args, **_kwargs):
        return [0, 4000]


class _ErrorRedis:
    async def eval(self, *_args, **_kwargs):
        raise ConnectionError("redis down")


class _MemoryFallback:
    async def check(
        self, _identifier: str, now=None, max_requests=None, tier="default"
    ):
        _ = (max_requests, tier)
        from app.middleware.rate_limit.backends import RateLimitResult

        return RateLimitResult(allowed=True)

    async def reset(self):
        return None


def run(coro):
    return asyncio.run(coro)


def test_factory_records_memory_selection_and_init_fallback(monkeypatch):
    from app.middleware.rate_limit import factory as module

    fallback = _Counter()
    selected = _Counter()
    monkeypatch.setattr(
        module,
        "record_fallback_event",
        lambda reason: fallback.add(1, {"reason": reason}),
    )
    monkeypatch.setattr(
        module,
        "record_backend_selection",
        lambda backend: selected.add(1, {"backend": backend}),
    )

    settings = Settings(env="local", rate_limit_backend="redis", rate_limit_redis_dsn="redis://localhost:6379/0")
    backend = create_rate_limit_backend(settings, redis_client=None)

    assert isinstance(backend, RedisRateLimitBackend)
    assert fallback.calls == []
    assert selected.calls[-1][1]["backend"] == "redis"


def test_redis_backend_records_deny_counter(monkeypatch):
    from app.middleware.rate_limit import backends as module

    deny = _Counter()
    monkeypatch.setattr(
        module,
        "record_rate_limit_deny",
        lambda backend, tier="default": deny.add(1, {"backend": backend, "tier": tier}),
    )

    backend = RedisRateLimitBackend(
        redis_client=_DenyRedis(),
        max_requests=1,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rl",
    )

    result = run(backend.check("deny", now=1))
    assert result.allowed is False
    assert deny.calls[-1][1]["backend"] == "redis"


def test_redis_backend_records_runtime_fallback_events(monkeypatch):
    from app.middleware.rate_limit import backends as module

    errors = _Counter()
    fallback = _Counter()
    monkeypatch.setattr(
        module,
        "record_backend_error",
        lambda backend, error_type: errors.add(
            1, {"backend": backend, "error_type": error_type}
        ),
    )
    monkeypatch.setattr(
        module,
        "record_fallback_event",
        lambda reason: fallback.add(1, {"reason": reason}),
    )

    backend = RedisRateLimitBackend(
        redis_client=_ErrorRedis(),
        max_requests=1,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rl",
        fallback_backend=_MemoryFallback(),
    )

    result = run(backend.check("err", now=1))

    assert result.allowed is True
    assert errors.calls[-1][1]["backend"] == "redis"
    assert errors.calls[-1][1]["error_type"] == "ConnectionError"
    assert fallback.calls[-1][1]["reason"] == "runtime_redis_error_fallback_memory"
