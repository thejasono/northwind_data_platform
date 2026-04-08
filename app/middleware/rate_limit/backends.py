from __future__ import annotations

import asyncio
import inspect
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Protocol

from app.observability.rate_limit_metrics import (
    record_backend_error,
    record_fallback_event,
    record_rate_limit_deny,
)

from .keys import build_redis_key

logger = logging.getLogger(__name__)


@dataclass
class RateLimitResult:
    allowed: bool
    retry_after_seconds: int = 0


class RateLimitBackend(Protocol):
    async def check(
        self,
        identifier: str,
        now: float | None = None,
        max_requests: int | None = None,
        tier: str = "default",
    ) -> RateLimitResult: ...

    async def reset(self) -> None: ...


async def probe_redis_client(redis_client: Any) -> tuple[bool, str]:
    ping_callable = getattr(redis_client, "ping", None)
    if ping_callable is None:
        return (False, "redis_ping_unsupported")

    try:
        ping_result = ping_callable()
        if inspect.isawaitable(ping_result):
            ping_result = await ping_result
    except Exception:  # noqa: BLE001
        return (False, "redis_ping_failed")

    if ping_result is True or str(ping_result).upper() == "PONG":
        return (True, "redis_ping_ok")
    return (False, "redis_ping_unexpected_response")


@dataclass
class _MemoryEntry:
    entries: Deque[float] = field(default_factory=deque)
    last_seen: float = 0.0


class MemoryRateLimitBackend:
    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: int,
        identifier_ttl_seconds: int,
        max_identifiers: int,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.identifier_ttl_seconds = identifier_ttl_seconds
        self.max_identifiers = max_identifiers
        self.entries: dict[str, _MemoryEntry] = {}
        self._lock = asyncio.Lock()

    async def check(
        self,
        identifier: str,
        now: float | None = None,
        max_requests: int | None = None,
        tier: str = "default",
    ) -> RateLimitResult:
        check_now = now if now is not None else time.monotonic()

        async with self._lock:
            state = self.entries.get(identifier)
            if state is not None:
                while (
                    state.entries and check_now - state.entries[0] > self.window_seconds
                ):
                    state.entries.popleft()
                if (
                    not state.entries
                    and check_now - state.last_seen > self.identifier_ttl_seconds
                ):
                    del self.entries[identifier]
                    state = None

            state = self.entries.get(identifier)
            if state is None:
                if len(self.entries) >= self.max_identifiers:
                    eviction_identifier = min(
                        self.entries,
                        key=lambda key: (self.entries[key].last_seen, key),
                    )
                    del self.entries[eviction_identifier]
                state = _MemoryEntry(last_seen=check_now)
                self.entries[identifier] = state
            else:
                state.last_seen = check_now

            limit = max_requests if max_requests is not None else self.max_requests
            if len(state.entries) >= limit:
                if state.entries:
                    retry_after = max(
                        1,
                        math.ceil(self.window_seconds - (check_now - state.entries[0])),
                    )
                else:
                    retry_after = self.window_seconds
                record_rate_limit_deny("memory", tier=tier)
                return RateLimitResult(allowed=False, retry_after_seconds=retry_after)

            state.entries.append(check_now)
            return RateLimitResult(allowed=True)

    async def reset(self) -> None:
        async with self._lock:
            self.entries.clear()


class RedisRateLimitBackend:
    _LUA_SCRIPT = """
    local key = KEYS[1]
    local max_requests = tonumber(ARGV[1])
    local ttl_ms = tonumber(ARGV[2])

    local current = redis.call('INCR', key)
    if current == 1 then
      redis.call('PEXPIRE', key, ttl_ms)
    end

    local pttl = redis.call('PTTL', key)
    if pttl < 0 then
      pttl = ttl_ms
    end

    if current > max_requests then
      return {0, pttl}
    end
    return {1, pttl}
    """.strip()

    def __init__(
        self,
        *,
        redis_client: Any,
        max_requests: int,
        window_seconds: int,
        ttl_seconds: int,
        key_prefix: str,
        fallback_backend: RateLimitBackend | None = None,
        recovery_probe_seconds: int = 5,
    ) -> None:
        self._redis = redis_client
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.ttl_seconds = ttl_seconds
        self.key_prefix = key_prefix
        self._fallback_backend = fallback_backend
        self._degraded_to_fallback = False
        self._last_probe_attempt = 0.0
        self._recovery_probe_seconds = max(1, recovery_probe_seconds)

    async def _check_redis(
        self, identifier: str, check_now: float, max_requests: int, tier: str
    ) -> RateLimitResult:
        key = build_redis_key(
            prefix=self.key_prefix,
            identifier=identifier,
            window_seconds=self.window_seconds,
            now=check_now,
        )
        allowed, pttl = await self._redis.eval(
            self._LUA_SCRIPT,
            1,
            key,
            max_requests,
            self.ttl_seconds * 1000,
        )
        retry_after = max(1, math.ceil(int(pttl) / 1000)) if not int(allowed) else 0
        if not int(allowed):
            record_rate_limit_deny("redis", tier=tier)
        return RateLimitResult(
            allowed=bool(int(allowed)), retry_after_seconds=retry_after
        )

    async def check(
        self,
        identifier: str,
        now: float | None = None,
        max_requests: int | None = None,
        tier: str = "default",
    ) -> RateLimitResult:
        check_now = now if now is not None else time.time()

        if self._degraded_to_fallback and self._fallback_backend is not None:
            if check_now - self._last_probe_attempt < self._recovery_probe_seconds:
                return await self._call_fallback_check(
                    identifier,
                    now=check_now,
                    max_requests=max_requests,
                    tier=tier,
                )

        try:
            self._last_probe_attempt = check_now
            limit = max_requests if max_requests is not None else self.max_requests
            result = await self._check_redis(identifier, check_now, limit, tier)
            if self._degraded_to_fallback:
                self._degraded_to_fallback = False
                logger.info(
                    "rate_limit_backend_transition",
                    extra={
                        "backend": "redis",
                        "error_type": "none",
                        "transition_reason": "runtime_recovered",
                    },
                )
                record_fallback_event("runtime_recovered_to_redis")
            return result
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "redis_rate_limit_check_failed",
                extra={
                    "backend": "redis",
                    "error_type": exc.__class__.__name__,
                    "error": str(exc),
                    "transition_reason": "runtime_degraded_to_fallback",
                },
            )
            record_backend_error("redis", exc.__class__.__name__)
            if self._fallback_backend is None:
                raise
            if not self._degraded_to_fallback:
                self._degraded_to_fallback = True
                record_fallback_event("runtime_redis_error_fallback_memory")
            return await self._call_fallback_check(
                identifier,
                now=check_now,
                max_requests=max_requests,
                tier=tier,
            )

    async def _call_fallback_check(
        self,
        identifier: str,
        *,
        now: float,
        max_requests: int | None,
        tier: str,
    ) -> RateLimitResult:
        if self._fallback_backend is None:
            msg = "_call_fallback_check called without fallback backend"
            raise RuntimeError(msg)

        limit = max_requests if max_requests is not None else self.max_requests
        return await self._fallback_backend.check(
            identifier,
            now=now,
            max_requests=limit,
            tier=tier,
        )

    async def health_probe(self) -> tuple[bool, str]:
        return await probe_redis_client(self._redis)

    async def reset(self) -> None:
        if self._fallback_backend is not None:
            await self._fallback_backend.reset()


__all__ = [
    "MemoryRateLimitBackend",
    "RateLimitBackend",
    "RateLimitResult",
    "RedisRateLimitBackend",
    "probe_redis_client",
]
