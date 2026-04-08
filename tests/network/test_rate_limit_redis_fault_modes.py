import asyncio

from app.middleware.rate_limit.backends import RedisRateLimitBackend


class LatencyInjectedRedis:
    def __init__(self, delay_seconds: float):
        self.delay_seconds = delay_seconds
        self.calls = 0

    async def eval(self, *_args, **_kwargs):
        self.calls += 1
        await asyncio.sleep(self.delay_seconds)
        return [1, 30000]


class DropThenRecoverRedis:
    def __init__(self):
        self.calls = 0

    async def eval(self, *_args, **_kwargs):
        self.calls += 1
        if self.calls == 1:
            raise ConnectionError("simulated connection drop")
        return [1, 30000]


class AlwaysDenyRedis:
    async def eval(self, *_args, **_kwargs):
        return [0, 2100]


class MemoryFallback:
    def __init__(self):
        self.calls = 0
        self.args = []

    async def check(self, identifier: str, now=None, max_requests=None, tier="default"):
        self.calls += 1
        self.args.append((identifier, now, max_requests, tier))
        from app.middleware.rate_limit.backends import RateLimitResult

        return RateLimitResult(allowed=True, retry_after_seconds=0)

    async def reset(self):
        return None


def run(coro):
    return asyncio.run(coro)


def test_redis_backend_tolerates_latency_injection():
    backend = RedisRateLimitBackend(
        redis_client=LatencyInjectedRedis(delay_seconds=0.01),
        max_requests=3,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rl",
    )

    result = run(backend.check("latency-id", now=1))

    assert result.allowed is True


def test_redis_backend_uses_redis_path_without_fallback_when_healthy():
    fallback = MemoryFallback()
    backend = RedisRateLimitBackend(
        redis_client=LatencyInjectedRedis(delay_seconds=0),
        max_requests=3,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rl",
        fallback_backend=fallback,
    )

    result = run(backend.check("healthy-id", now=1, max_requests=2, tier="analytics"))

    assert result.allowed is True
    assert fallback.calls == 0


def test_redis_backend_connection_drop_falls_back_then_recovers():
    redis = DropThenRecoverRedis()
    fallback = MemoryFallback()
    backend = RedisRateLimitBackend(
        redis_client=redis,
        max_requests=3,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rl",
        fallback_backend=fallback,
        recovery_probe_seconds=1,
    )

    first = run(backend.check("drop-id", now=1, max_requests=4, tier="write"))
    assert first.allowed is True
    assert fallback.calls == 1
    assert fallback.args[-1] == ("drop-id", 1, 4, "write")

    second = run(backend.check("drop-id", now=2.5, max_requests=4, tier="write"))
    assert second.allowed is True
    assert redis.calls >= 2
    assert fallback.calls == 1


def test_redis_backend_retry_after_is_calculated_from_pttl_ms():
    backend = RedisRateLimitBackend(
        redis_client=AlwaysDenyRedis(),
        max_requests=1,
        window_seconds=30,
        ttl_seconds=30,
        key_prefix="rl",
    )

    denied = run(backend.check("deny-id", now=1))

    assert denied.allowed is False
    assert denied.retry_after_seconds == 3
