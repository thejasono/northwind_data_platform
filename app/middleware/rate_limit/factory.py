from __future__ import annotations

import logging
from typing import Any

from app.core.config import Settings
from app.observability.rate_limit_metrics import (
    record_backend_selection,
    record_fallback_event,
)

from .backends import MemoryRateLimitBackend, RateLimitBackend, RedisRateLimitBackend

logger = logging.getLogger(__name__)


def _build_memory_backend(settings: Settings) -> MemoryRateLimitBackend:
    return MemoryRateLimitBackend(
        max_requests=settings.rate_limit_max_requests,
        window_seconds=settings.rate_limit_window_seconds,
        identifier_ttl_seconds=settings.rate_limit_identifier_ttl_seconds,
        max_identifiers=settings.rate_limit_max_identifiers,
    )


def create_rate_limit_backend(
    settings: Settings, *, redis_client: Any | None = None
) -> RateLimitBackend:
    if settings.rate_limit_backend == "redis":
        candidate_client: Any | None = redis_client
        if candidate_client is None and settings.rate_limit_redis_dsn:
            try:
                from redis import asyncio as redis_asyncio  # type: ignore

                candidate_client = redis_asyncio.from_url(
                    settings.rate_limit_redis_dsn,
                    encoding="utf-8",
                    decode_responses=True,
                )
            except Exception as exc:  # pragma: no cover
                logger.warning(
                    "failed_to_initialize_redis_rate_limit_backend",
                    extra={
                        "backend": "redis",
                        "error_type": exc.__class__.__name__,
                        "transition_reason": "init_client_failure_fallback_memory",
                    },
                )
                record_fallback_event("init_redis_client_failure")
                candidate_client = None

        if candidate_client is not None:
            logger.info("rate_limit_backend_selected", extra={"backend": "redis"})
            record_backend_selection("redis")
            return RedisRateLimitBackend(
                redis_client=candidate_client,
                max_requests=settings.rate_limit_max_requests,
                window_seconds=settings.rate_limit_window_seconds,
                ttl_seconds=settings.rate_limit_redis_ttl_seconds,
                key_prefix=settings.rate_limit_redis_key_prefix,
                fallback_backend=_build_memory_backend(settings),
                recovery_probe_seconds=settings.rate_limit_redis_recovery_probe_seconds,
            )

        logger.warning(
            "redis_rate_limit_backend_requested_without_client_falling_back_to_memory",
            extra={
                "backend": "redis",
                "error_type": "missing_client",
                "transition_reason": "init_missing_client_fallback_memory",
            },
        )
        record_fallback_event("init_redis_requested_without_client")

    logger.info("rate_limit_backend_selected", extra={"backend": "memory"})
    record_backend_selection("memory")
    return _build_memory_backend(settings)


__all__ = ["create_rate_limit_backend"]
