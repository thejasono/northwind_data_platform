from __future__ import annotations

import asyncio
from dataclasses import dataclass

from app.core import dependencies as api_dependencies
from app.auth import APIKeyStore
from app.core.config import Settings
from app.core.readiness import ReadinessCache
from app.lifecycle import runtime as lifecycle_runtime
from app.middleware.rate_limit.factory import create_rate_limit_backend
from app.observability import HttpMetricsRecorder


@dataclass
class AppContainer:
    api_key_store: APIKeyStore
    rate_limit_backend: object
    readiness_cache: ReadinessCache
    shutdown_event: asyncio.Event
    http_metrics_recorder: HttpMetricsRecorder | None


_runtime_container: AppContainer | None = None


def build_container(settings: Settings) -> AppContainer:
    return AppContainer(
        api_key_store=APIKeyStore(settings),
        rate_limit_backend=create_rate_limit_backend(settings),
        readiness_cache=ReadinessCache(settings.readiness_cache_ttl_seconds),
        shutdown_event=asyncio.Event(),
        http_metrics_recorder=None,
    )


def get_runtime_container() -> AppContainer:
    if _runtime_container is None:
        raise RuntimeError("runtime container has not been initialized")
    return _runtime_container



def initialize_runtime_state(
    container: AppContainer,
    *,
    runtime_settings: Settings | None = None,
    runtime_db: object | None = None,
    api_key_store: APIKeyStore | None = None,
    rate_limit_backend: object | None = None,
) -> None:
    global _runtime_container
    _runtime_container = container

    # Explicit overrides are retained for test compatibility; container state remains canonical.
    if api_key_store is not None and container.api_key_store is not api_key_store:
        container.api_key_store = api_key_store
    if rate_limit_backend is not None and container.rate_limit_backend is not rate_limit_backend:
        container.rate_limit_backend = rate_limit_backend

    resolved_api_key_store = container.api_key_store
    if api_dependencies._api_key_store is not resolved_api_key_store:
        api_dependencies._api_key_store = resolved_api_key_store
    if lifecycle_runtime._readiness_cache is not container.readiness_cache:
        lifecycle_runtime._readiness_cache = container.readiness_cache
    if lifecycle_runtime._rate_limit_backend is not container.rate_limit_backend:
        lifecycle_runtime._rate_limit_backend = container.rate_limit_backend
    if lifecycle_runtime._shutdown_event is not container.shutdown_event:
        lifecycle_runtime._shutdown_event = container.shutdown_event
    if lifecycle_runtime._http_metrics_recorder is not container.http_metrics_recorder:
        lifecycle_runtime._http_metrics_recorder = container.http_metrics_recorder
    if runtime_settings is not None and lifecycle_runtime.settings is not runtime_settings:
        lifecycle_runtime.settings = runtime_settings
    if runtime_db is not None and lifecycle_runtime.db is not runtime_db:
        lifecycle_runtime.db = runtime_db
