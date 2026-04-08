import asyncio
import os

import pytest
from redis import asyncio as redis_asyncio

from app.core.config import Settings
from app.middleware.rate_limit import RedisRateLimitBackend, create_rate_limit_backend


@pytest.mark.skipif(
    not os.getenv("RATE_LIMIT_REDIS_DSN"),
    reason="requires RATE_LIMIT_REDIS_DSN and provisioned Redis service",
)
def test_redis_backend_round_trip_and_limits():
    async def _run() -> None:
        dsn = os.environ["RATE_LIMIT_REDIS_DSN"]
        client = redis_asyncio.from_url(dsn, encoding="utf-8", decode_responses=True)

        settings = Settings(
            rate_limit_backend="redis",
            rate_limit_redis_dsn=dsn,
            rate_limit_max_requests=3,
            rate_limit_window_seconds=30,
            rate_limit_redis_ttl_seconds=30,
            rate_limit_redis_key_prefix="ci_rate_limit",
        )
        backend = create_rate_limit_backend(settings, redis_client=client)
        assert isinstance(backend, RedisRateLimitBackend)

        identifier = "redis-integration-key"
        if hasattr(client, "flushdb"):
            await client.flushdb()

        first = await backend.check(identifier, now=1)
        second = await backend.check(identifier, now=2)
        third = await backend.check(identifier, now=3)
        blocked = await backend.check(identifier, now=4)

        assert first.allowed is True
        assert second.allowed is True
        assert third.allowed is True
        assert blocked.allowed is False
        assert blocked.retry_after_seconds > 0

        await client.aclose()

    asyncio.run(_run())


@pytest.mark.skipif(
    not os.getenv("RATE_LIMIT_REDIS_DSN"),
    reason="requires RATE_LIMIT_REDIS_DSN and provisioned Redis service",
)
def test_redis_backend_recovers_with_new_client_after_connection_close():
    async def _run() -> None:
        dsn = os.environ["RATE_LIMIT_REDIS_DSN"]
        first_client = redis_asyncio.from_url(
            dsn, encoding="utf-8", decode_responses=True
        )

        settings = Settings(
            rate_limit_backend="redis",
            rate_limit_redis_dsn=dsn,
            rate_limit_max_requests=2,
            rate_limit_window_seconds=30,
            rate_limit_redis_ttl_seconds=30,
            rate_limit_redis_key_prefix="ci_rate_limit",
        )
        first_backend = create_rate_limit_backend(settings, redis_client=first_client)
        first = await first_backend.check("reconnect-id", now=1)
        assert first.allowed is True

        await first_client.aclose()

        second_client = redis_asyncio.from_url(
            dsn, encoding="utf-8", decode_responses=True
        )
        second_backend = create_rate_limit_backend(settings, redis_client=second_client)
        second = await second_backend.check("reconnect-id", now=2)
        assert second.allowed is True
        await second_client.aclose()

    asyncio.run(_run())
