from __future__ import annotations

import asyncio
import hashlib
import logging

from fastapi import Request, status
from fastapi.responses import JSONResponse

from ..core.dependencies import api_key_store
from ..core import config as config_module
from .errors import error_content, error_response
from .probes import PROBE_PATHS
from .rate_limit.policy import resolve_tier_and_limit
from .transport import _resolve_client_ip

logger = logging.getLogger(__name__)

# Backward-compatible alias used by tests and runtime patching helpers.
settings = config_module.settings


def get_rate_limit_backend():
    from ..bootstrap.container import get_runtime_container

    return get_runtime_container().rate_limit_backend


def reset_rate_limits() -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(get_rate_limit_backend().reset())
        return

    loop.create_task(get_rate_limit_backend().reset())


def set_rate_limit_backend(backend: object) -> None:
    from ..bootstrap.container import get_runtime_container

    get_runtime_container().rate_limit_backend = backend


async def enforce_request_size_limit(request: Request, call_next):
    active_settings = settings
    if not active_settings.request_size_limit_enabled or request.url.path in PROBE_PATHS:
        return await call_next(request)

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_size = int(content_length)
        except ValueError:
            declared_size = None
        if declared_size is not None and declared_size > active_settings.max_request_bytes:
            return error_response(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail={
                    "code": "payload_too_large",
                    "message": "Request payload exceeds configured size limit.",
                },
                request=request,
            )

    body = await request.body()
    if len(body) > active_settings.max_request_bytes:
        return error_response(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "code": "payload_too_large",
                "message": "Request payload exceeds configured size limit.",
            },
            request=request,
        )

    return await call_next(request)


async def enforce_rate_limit(request: Request, call_next):
    active_settings = settings
    path = request.url.path
    if path in PROBE_PATHS:
        return await call_next(request)

    identifier = None
    auth_context = getattr(request.state, "auth_context", None)
    principal_type = getattr(auth_context, "principal_type", None)
    principal_id = getattr(auth_context, "principal_id", None)
    if principal_type and principal_id:
        identifier = f"principal:{principal_type}:{principal_id}"

    provided_key = request.headers.get("X-API-Key")
    if not identifier and provided_key and api_key_store().authenticate(provided_key):
        identifier = provided_key

    if not identifier:
        identifier = "anonymous"
        client_ip = _resolve_client_ip(request)
        if client_ip:
            identifier = f"client:{client_ip}"

    route = request.scope.get("route")
    path_template = getattr(route, "path", request.url.path)
    actor_role = getattr(getattr(request.state, "auth_context", None), "role", None)
    tier_name, tier_limit = resolve_tier_and_limit(
        request_method=request.method,
        path_template=path_template,
        role=actor_role,
        settings=active_settings,
    )

    backend = get_rate_limit_backend()
    result = await backend.check(identifier, max_requests=tier_limit, tier=tier_name)
    if not result.allowed:
        content = error_content(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Try again later.",
            request=request,
        )
        response = JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content=content,
        )
        response.headers["X-Request-ID"] = content["request_id"]
        if result.retry_after_seconds > 0:
            response.headers["Retry-After"] = str(result.retry_after_seconds)
        safe_identifier = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:16]
        logger.warning(
            "rate_limit_denied",
            extra={
                "identifier": f"redacted:{safe_identifier}",
                "path": request.url.path,
                "method": request.method,
                "retry_after_seconds": result.retry_after_seconds,
                "backend": backend.__class__.__name__,
                "tier": tier_name,
                "tier_limit": tier_limit,
            },
        )
        return response

    return await call_next(request)


__all__ = [
    "enforce_rate_limit",
    "enforce_request_size_limit",
    "reset_rate_limits",
    "set_rate_limit_backend",
]
