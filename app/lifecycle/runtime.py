from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import FastAPI, Response, status
from fastapi.responses import JSONResponse

from ..core.dependencies import api_key_store
from ..contracts.api_contract import ROUTE_POLICY_REGISTRY
from ..core.config import settings
from ..core.readiness import ReadinessCache, check_downstream
from ..db import db
from ..observability import (
    HttpMetricsRecorder,
    configure_metrics,
    shutdown_metrics,
    shutdown_tracing,
)
from ..observability.incident_metrics import (
    record_dependency_failure,
    record_lifecycle_event,
    record_readiness_failure,
)

logger = logging.getLogger(__name__)

_shutdown_event = asyncio.Event()
_http_metrics_recorder: HttpMetricsRecorder | None = None
_readiness_cache = ReadinessCache(settings.readiness_cache_ttl_seconds)
_rate_limit_backend: object | None = None
_startup_state = "INIT"
_startup_state_updated_at = dt.datetime.now(dt.timezone.utc)
_startup_last_error: str | None = None
_READINESS_RETRY_AFTER_SECONDS = 5

_startup_invariant_validator: Callable[[Any], None]
_database_readiness_hook: Callable[[], None]
_shutdown_metrics_hook: Callable[[], None]
_shutdown_tracing_hook: Callable[[], None]


def lifespan_hooks():
    return (_startup_invariant_validator, _database_readiness_hook)


def shutdown_hooks():
    return (_shutdown_metrics_hook, _shutdown_tracing_hook)


def set_startup_hooks(
    *,
    startup_invariant_validator: Callable[[Any], None] | None = None,
    database_readiness: Callable[[], None] | None = None,
) -> None:
    global _startup_invariant_validator, _database_readiness_hook
    if startup_invariant_validator is not None:
        _startup_invariant_validator = startup_invariant_validator
    if database_readiness is not None:
        _database_readiness_hook = database_readiness


def set_shutdown_hooks(
    *,
    metrics_shutdown: Callable[[], None] | None = None,
    tracing_shutdown: Callable[[], None] | None = None,
) -> None:
    global _shutdown_metrics_hook, _shutdown_tracing_hook
    if metrics_shutdown is not None:
        _shutdown_metrics_hook = metrics_shutdown
    if tracing_shutdown is not None:
        _shutdown_tracing_hook = tracing_shutdown


def reset_runtime_hooks() -> None:
    set_startup_hooks(
        startup_invariant_validator=validate_operational_invariants,
        database_readiness=ensure_database_ready,
    )
    set_shutdown_hooks(
        metrics_shutdown=shutdown_metrics,
        tracing_shutdown=shutdown_tracing,
    )


def shutdown_event() -> asyncio.Event:
    return _shutdown_event


def _set_startup_state(state: str, *, error: str | None = None) -> None:
    global _startup_state, _startup_state_updated_at, _startup_last_error
    _startup_state = state
    _startup_state_updated_at = dt.datetime.now(dt.timezone.utc)
    _startup_last_error = error
    logger.info(
        "readiness_state_transition",
        extra={
            "event": "readiness_state_transition",
            "state": state,
            "error": error,
            "updated_at": _startup_state_updated_at.isoformat(),
        },
    )


def http_metrics_recorder() -> HttpMetricsRecorder | None:
    return _http_metrics_recorder


def validate_operational_invariants(config: Any) -> None:
    invariants = {
        "migration_timeout_seconds": config.migration_timeout_seconds,
        "rate_limit_window_seconds": config.rate_limit_window_seconds,
        "readiness_downstream_timeout_seconds": config.readiness_downstream_timeout_seconds,
    }
    invalid = {name: value for name, value in invariants.items() if value <= 0}
    if invalid:
        raise RuntimeError(f"Invalid operational invariants: {invalid}")
    if bool(getattr(config, "mutation_audit_required", False)) and not bool(
        getattr(config, "mutation_audit_enabled", False)
    ):
        raise RuntimeError(
            "Invalid operational invariants: MUTATION_AUDIT_REQUIRED requires MUTATION_AUDIT_ENABLED=true."
        )
    env = str(getattr(config, "env", "production")).lower()
    if env != "local":
        if not bool(getattr(config, "idempotency_enabled", False)):
            raise RuntimeError(
                "Invalid operational invariants: IDEMPOTENCY_ENABLED must be true when ENV is not local."
            )
        if not bool(getattr(config, "idempotency_enforce", False)):
            raise RuntimeError(
                "Invalid operational invariants: IDEMPOTENCY_ENFORCE must be true when ENV is not local."
            )
    logger.info("operational_invariants_loaded", extra=invariants)


def validate_transport_invariants(config: Any) -> None:
    env = str(getattr(config, "env", "production")).lower()
    trusted_proxy_enabled = bool(getattr(config, "trusted_proxy_enabled", False))
    trusted_proxy_sources = [
        source.strip()
        for source in getattr(config, "trusted_proxy_sources", [])
        if str(source).strip()
    ]
    require_bounded = bool(
        getattr(config, "transport_require_trusted_proxy_sources", False)
    )
    enforce_https = bool(getattr(config, "transport_enforce_https", False))
    hsts_enabled = bool(getattr(config, "transport_hsts_enabled", False))
    hsts_waived = bool(getattr(config, "transport_hsts_waived", False))

    if trusted_proxy_enabled and not trusted_proxy_sources:
        raise RuntimeError(
            "Transport invariant failed: TRUSTED_PROXY_SOURCES must be explicitly bounded when trusted proxy mode is enabled."
        )

    if require_bounded and not trusted_proxy_enabled:
        raise RuntimeError(
            "Transport invariant failed: TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES requires TRUSTED_PROXY_ENABLED=true."
        )

    if env in {"staging", "production"} and not enforce_https:
        raise RuntimeError(
            "Transport invariant failed: TRANSPORT_ENFORCE_HTTPS must be true when ENV is staging or production."
        )

    if env != "local" and not hsts_enabled and not hsts_waived:
        raise RuntimeError(
            "Transport invariant failed: non-local environments must set TRANSPORT_HSTS_ENABLED=true or explicitly set TRANSPORT_HSTS_WAIVED=true."
        )

    if hsts_enabled and not enforce_https:
        raise RuntimeError(
            "Transport invariant failed: TRANSPORT_HSTS_ENABLED=true requires TRANSPORT_ENFORCE_HTTPS=true."
        )

    logger.info(
        "transport_invariants_loaded",
        extra={
            "env": env,
            "transport_enforce_https": enforce_https,
            "transport_hsts_enabled": hsts_enabled,
            "transport_hsts_waived": hsts_waived,
            "trusted_proxy_enabled": trusted_proxy_enabled,
            "trusted_proxy_sources_count": len(trusted_proxy_sources),
            "transport_require_trusted_proxy_sources": require_bounded,
        },
    )


def validate_route_policy_coverage(application: FastAPI) -> None:
    missing: list[str] = []
    for route in application.routes:
        methods = getattr(route, "methods", None)
        path = getattr(route, "path", None)
        if not methods or not path or not path.startswith("/api/v1/"):
            continue
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            key = f"{method} {path}"
            policy = ROUTE_POLICY_REGISTRY.get(key)
            if policy is None:
                missing.append(key)
                continue
            if policy.required_scope == "none":
                missing.append(f"{key} (scope none not allowed for /api/v1)")

    if missing:
        raise RuntimeError(
            "Missing or invalid route auth policy entries: "
            + ", ".join(sorted(missing))
        )


def ensure_database_ready() -> None:
    _set_startup_state("WARMING")
    record_lifecycle_event("startup", "begin")
    logger.info("startup_begin")
    if not api_key_store().has_configured_key_source():
        raise RuntimeError(
            "At least one API key source must be configured (API_KEYS, API_KEY_HASHES, API_KEY_SECRET_PATH, or API_KEY_TABLE) before starting the API."
        )

    deadline = time.time() + settings.migration_timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            database = db
            database._get_pool()
            if settings.run_migrations_on_startup:
                database.run_migrations()
            database.check()
            if settings.mutation_audit_required:
                database.check_business_mutation_audit_sink()
            _set_startup_state("READY")
            record_lifecycle_event("startup", "ready")
            logger.info("startup_dependencies_ready")
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("database not ready yet", extra={"error": str(exc)})
            record_dependency_failure("database", "startup_check")
            last_error = exc
            time.sleep(2)

    if last_error:
        _set_startup_state("FAILED", error=str(last_error))
        logger.exception("startup checks failed", extra={"error": str(last_error)})
        record_lifecycle_event("startup", "failed")
        raise last_error


def setup_observability() -> None:
    global _http_metrics_recorder
    _http_metrics_recorder = configure_metrics(
        settings.tracing.service_name,
        settings.metrics,
        settings.tracing.exporter_endpoint,
        settings.env,
    )


async def shutdown_app() -> None:
    _shutdown_event.set()
    _set_startup_state("SHUTTING_DOWN")
    logger.info("shutdown_begin")
    record_lifecycle_event("shutdown", "begin")
    metrics_shutdown, tracing_shutdown = shutdown_hooks()
    try:
        metrics_shutdown()
    except Exception:  # noqa: BLE001
        logger.exception("failed to shut down metrics")
    try:
        tracing_shutdown()
    except Exception:  # noqa: BLE001
        logger.exception("failed to shut down tracing")
    try:
        db.close()
    except Exception:  # noqa: BLE001
        logger.exception("failed to close database pool")
    logger.info("shutdown_complete")
    record_lifecycle_event("shutdown", "complete")


def default_downstream_check(component: str, endpoint: str) -> dict[str, str]:
    return check_downstream(
        component=component,
        endpoint=endpoint,
        timeout_seconds=settings.readiness_downstream_timeout_seconds,
    )


def _isoformat_utc(timestamp: float) -> str:
    return dt.datetime.fromtimestamp(timestamp, tz=dt.timezone.utc).isoformat()


def _set_readiness_headers(
    response: Response | None,
    *,
    cache_state: str,
    expires_at_wall: float | None = None,
    checked_at_wall: float | None = None,
) -> None:
    if response is None:
        return
    response.headers["X-Readiness-Cache"] = cache_state
    if checked_at_wall is not None:
        response.headers["X-Readiness-Checked-At"] = _isoformat_utc(checked_at_wall)
    if expires_at_wall is not None:
        response.headers["X-Readiness-Expires-At"] = _isoformat_utc(expires_at_wall)


def _cached_or_shutdown_readiness_response(
    response: Response | None,
) -> dict | JSONResponse | None:
    now = dt.datetime.now(dt.timezone.utc).isoformat()

    def _build_503_payload(state: str, *, dependency_error: str | None = None) -> dict[str, Any]:
        dependencies: dict[str, dict[str, str]] = {
            "database": {
                "status": "failed" if dependency_error else "pending",
                "error": dependency_error or "",
            },
            "migrations": {"status": "pending"},
            "audit_sink": {"status": "pending"},
        }
        if state == "SHUTTING_DOWN":
            dependencies["database"] = {"status": "failed", "error": "shutting_down"}
        payload = {
            "status": "unhealthy",
            "state": state,
            "dependencies": dependencies,
            "last_error": _startup_last_error or dependency_error,
            "retry_after_seconds": _READINESS_RETRY_AFTER_SECONDS,
            "updated_at": _startup_state_updated_at.isoformat(),
            # legacy fields retained for backward compatibility
            "timestamp": now,
            "components": [
                {
                    "component": "lifecycle",
                    "status": "unhealthy",
                    "reason": "shutting_down"
                    if state == "SHUTTING_DOWN"
                    else "startup_not_ready",
                }
            ],
        }
        return payload

    if shutdown_event().is_set():
        payload = _build_503_payload("SHUTTING_DOWN", dependency_error="shutting_down")
        _readiness_cache.clear()
        json_response = JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload
        )
        json_response.headers["Retry-After"] = str(_READINESS_RETRY_AFTER_SECONDS)
        _set_readiness_headers(
            json_response,
            cache_state="miss",
            checked_at_wall=time.time(),
        )
        return json_response

    if _startup_state in {"INIT", "WARMING", "FAILED"}:
        payload = _build_503_payload(_startup_state)
        json_response = JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload
        )
        json_response.headers["Retry-After"] = str(_READINESS_RETRY_AFTER_SECONDS)
        _set_readiness_headers(
            json_response,
            cache_state="miss",
            checked_at_wall=time.time(),
        )
        return json_response

    _readiness_cache.update_ttl(settings.readiness_cache_ttl_seconds)
    cached = _readiness_cache.get()
    if cached is None:
        return None

    _set_readiness_headers(
        response,
        cache_state="hit",
        checked_at_wall=cached.created_at_wall,
        expires_at_wall=cached.expires_at_wall,
    )
    if cached.status_code != status.HTTP_200_OK:
        json_response = JSONResponse(status_code=cached.status_code, content=cached.payload)
        _set_readiness_headers(
            json_response,
            cache_state="hit",
            checked_at_wall=cached.created_at_wall,
            expires_at_wall=cached.expires_at_wall,
        )
        return json_response
    return cached.payload


def _resolve_redis_probe_sync(active_backend: object | None) -> tuple[bool, str]:
    if hasattr(active_backend, "health_probe"):
        try:
            return asyncio.run(active_backend.health_probe())
        except Exception:  # noqa: BLE001
            return False, "redis_probe_execution_failed"
    return False, "redis_backend_not_active"


async def _resolve_redis_probe_async(active_backend: object | None) -> tuple[bool, str]:
    if hasattr(active_backend, "health_probe"):
        try:
            return await active_backend.health_probe()
        except Exception:  # noqa: BLE001
            return False, "redis_probe_execution_failed"
    return False, "redis_backend_not_active"


def _build_readiness_payload(
    store,
    *,
    downstream_check,
    redis_probe_result: tuple[bool, str] | None = None,
) -> tuple[dict[str, Any], int]:
    checker = downstream_check or default_downstream_check
    readiness = [{"component": "database", "status": "ok", "reason": "database_ok"}]
    overall_status = "ready"

    try:
        store.check()
    except Exception:  # noqa: BLE001
        overall_status = "unhealthy"
        readiness[0]["status"] = "unhealthy"
        readiness[0]["reason"] = "database_dependency_unhealthy"
        readiness[0]["error"] = "dependency_unhealthy"
        record_readiness_failure("database", "dependency_unhealthy")
        record_dependency_failure("database", "readiness_check")

    for index, endpoint in enumerate(settings.readiness_downstream_endpoints, start=1):
        component = f"downstream_{index}"
        try:
            component_status = checker(component, endpoint)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "downstream_readiness_check_failed",
                extra={"component": component, "error": str(exc)},
            )
            component_status = {
                "component": component,
                "status": "unhealthy",
                "reason": "downstream_dependency_unhealthy",
            }
        if "reason" not in component_status and "error" in component_status:
            component_status["reason"] = str(component_status["error"])
        component_status.setdefault("reason", "downstream_ok")
        readiness.append(component_status)
        if component_status["status"] != "ok":
            overall_status = "unhealthy"
            record_readiness_failure(
                component, component_status.get("reason", "dependency_unhealthy")
            )
            record_dependency_failure(component, "readiness_check")

    if settings.rate_limit_backend == "redis":
        configured_degraded_mode = bool(
            settings.readiness_allow_rate_limit_redis_degraded
        )
        redis_is_healthy, reason = redis_probe_result or (
            False,
            "redis_backend_not_active",
        )
        redis_component = {
            "component": "rate_limit_redis",
            "status": "ok",
            "reason": "redis_ping_ok" if redis_is_healthy else reason,
        }
        if not redis_is_healthy:
            redis_component["status"] = (
                "degraded" if configured_degraded_mode else "unhealthy"
            )
            redis_component["reason"] = reason

        readiness.append(redis_component)
        if redis_component["status"] == "unhealthy":
            overall_status = "unhealthy"
            record_readiness_failure("rate_limit_redis", redis_component["reason"])
            record_dependency_failure("rate_limit_redis", "readiness_check")

    dependencies = {
        component["component"]: {
            "status": (
                "ok"
                if component["status"] in {"ok", "degraded"}
                else "failed"
            ),
            **(
                {"error": component.get("reason", "dependency_unhealthy")}
                if component["status"] not in {"ok", "degraded"}
                else {}
            ),
        }
        for component in readiness
    }

    payload = {
        "status": overall_status,
        "state": "READY" if overall_status == "ready" else "FAILED",
        "dependencies": dependencies,
        "ready_at": _startup_state_updated_at.isoformat(),
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        "components": readiness,
    }
    response_status = (
        status.HTTP_200_OK
        if overall_status == "ready"
        else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return payload, response_status


def _finalize_readiness_response(
    *,
    payload: dict[str, Any],
    response_status: int,
    response: Response | None,
) -> dict | JSONResponse:
    _readiness_cache.set(payload=payload, status_code=response_status)
    latest = _readiness_cache.get()
    if latest is not None:
        _set_readiness_headers(
            response,
            cache_state="miss",
            checked_at_wall=latest.created_at_wall,
            expires_at_wall=latest.expires_at_wall,
        )

    if response_status != status.HTTP_200_OK:
        json_response = JSONResponse(status_code=response_status, content=payload)
        json_response.headers["Retry-After"] = str(_READINESS_RETRY_AFTER_SECONDS)
        if latest is not None:
            _set_readiness_headers(
                json_response,
                cache_state="miss",
                checked_at_wall=latest.created_at_wall,
                expires_at_wall=latest.expires_at_wall,
            )
        return json_response

    return payload


def readiness_payload(
    store,
    downstream_check=None,
    rate_limit_backend=None,
    response: Response | None = None,
) -> dict | JSONResponse:
    cached_or_shutdown = _cached_or_shutdown_readiness_response(response)
    if cached_or_shutdown is not None:
        return cached_or_shutdown

    active_backend = rate_limit_backend or _rate_limit_backend
    payload, response_status = _build_readiness_payload(
        store,
        downstream_check=downstream_check,
        redis_probe_result=(
            _resolve_redis_probe_sync(active_backend)
            if settings.rate_limit_backend == "redis"
            else None
        ),
    )
    return _finalize_readiness_response(
        payload=payload,
        response_status=response_status,
        response=response,
    )


async def readiness_payload_async(
    store,
    downstream_check=None,
    rate_limit_backend=None,
    response: Response | None = None,
) -> dict | JSONResponse:
    cached_or_shutdown = _cached_or_shutdown_readiness_response(response)
    if cached_or_shutdown is not None:
        return cached_or_shutdown

    active_backend = rate_limit_backend or _rate_limit_backend
    payload, response_status = _build_readiness_payload(
        store,
        downstream_check=downstream_check,
        redis_probe_result=(
            await _resolve_redis_probe_async(active_backend)
            if settings.rate_limit_backend == "redis"
            else None
        ),
    )
    return _finalize_readiness_response(
        payload=payload,
        response_status=response_status,
        response=response,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_invariants, ensure_ready = lifespan_hooks()
    validate_invariants(settings)
    validate_transport_invariants(settings)
    validate_route_policy_coverage(app)
    ensure_ready()
    setup_observability()
    try:
        yield
    finally:
        await shutdown_app()


reset_runtime_hooks()
