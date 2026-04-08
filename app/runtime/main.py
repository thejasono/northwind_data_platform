"""FastAPI application composition root."""

from __future__ import annotations

import time
from fastapi import FastAPI, HTTPException, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi

from ..routes import public_router, read_router, write_router
from ..auth.models import AuthContext
from ..core.dependencies import get_db
from ..routes.schemas.common import ErrorResponse
from ..bootstrap.container import build_container, initialize_runtime_state
from ..core.config import settings
from ..db import db
from ..errors.handlers import (
    handle_generic_exception,
    handle_http_exception,
    handle_validation_exception,
)
from ..lifecycle import runtime as lifecycle_runtime
from ..lifecycle.runtime import lifespan, validate_operational_invariants
from ..middleware import transport as transport_module
from ..middleware.contracts import (
    add_deprecation_headers,
    enforce_route_contract,
)
from ..middleware import limits as limits_module
from ..middleware.limits import (
    enforce_rate_limit,
    enforce_request_size_limit,
    reset_rate_limits as reset_middleware_rate_limits,
)
from ..middleware.request_context import add_request_id
from ..middleware.probes import PROBE_PATHS
from ..middleware.transport import add_transport_security_headers, enforce_transport_policy
from ..observability import (
    configure_tracing_with_settings,
    instrument_fastapi,
    instrument_psycopg2_tracing,
)

container = build_container(settings)

initialize_runtime_state(container, runtime_settings=settings, runtime_db=db)


def reset_rate_limits() -> None:
    reset_middleware_rate_limits()


def ensure_database_ready() -> None:
    lifecycle_runtime.ensure_database_ready()


lifecycle_runtime.set_startup_hooks(
    startup_invariant_validator=validate_operational_invariants,
    database_readiness=ensure_database_ready,
)


app = FastAPI(
    title="Backend Data Platform API",
    version="0.1.0",
    lifespan=lifespan,
    description=(
        "All requests require `X-API-Key` credentials. `Authorization: Bearer <token>` is accepted only when "
        "`AUTH_BEARER_ENABLED=true`; when disabled, bearer credentials are rejected with `401` and are never "
        "reinterpreted as API keys. Requests are rate limited to "
        f"{settings.rate_limit_max_requests} requests per {settings.rate_limit_window_seconds}-second window. "
        "Versioned public endpoints are published under `/api/v1`; `/health` and `/ready` are operational probes, "
        "and OTEL exporter URLs such as `/v1/metrics` are collector endpoints, not API route versions."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
            "content": {
                "application/json": {
                    "example": {"detail": "Invalid or missing API key."}
                }
            },
        },
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "model": ErrorResponse,
            "description": "Rate limited",
            "content": {
                "application/json": {
                    "example": {"detail": "Rate limit exceeded. Try again later."}
                }
            },
        },
        status.HTTP_500_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Server error",
            "content": {
                "application/json": {
                    "example": {"detail": "API keys are not configured on the server."}
                }
            },
        },
    },
)

app.middleware("http")(add_request_id)
app.middleware("http")(add_transport_security_headers)
app.middleware("http")(add_deprecation_headers)
app.middleware("http")(enforce_route_contract)
app.middleware("http")(enforce_transport_policy)
app.middleware("http")(enforce_request_size_limit)
app.middleware("http")(enforce_rate_limit)

if settings.cors_allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=settings.cors_allow_credentials,
        allow_methods=settings.cors_allow_methods,
        allow_headers=settings.cors_allow_headers,
    )

app.add_exception_handler(HTTPException, handle_http_exception)
app.add_exception_handler(RequestValidationError, handle_validation_exception)
app.add_exception_handler(Exception, handle_generic_exception)

app.include_router(public_router)
app.include_router(write_router, prefix="/api/v1")
app.include_router(read_router, prefix="/api/v1")

# Instrument request tracing after routes/middleware are registered, but before runtime startup.
configure_tracing_with_settings(settings.tracing)
instrument_fastapi(app)
instrument_psycopg2_tracing()


def _custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
        description=app.description,
    )
    components = schema.setdefault("components", {})
    security_schemes = components.setdefault("securitySchemes", {})
    security_schemes["ApiKeyAuth"] = {
        "type": "apiKey",
        "in": "header",
        "name": "X-API-Key",
    }
    security_schemes["BearerAuth"] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
    }

    active_auth_modes = ["api_key"] + (
        ["bearer"] if settings.auth_bearer_enabled else []
    )
    auth_invariant = (
        "Bearer tokens are accepted only when AUTH_BEARER_ENABLED=true; when false, any bearer token is rejected with 401 and no API-key fallback is attempted."
    )

    for path, path_item in schema.get("paths", {}).items():
        for method, operation in path_item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            if path in PROBE_PATHS:
                operation["security"] = []
                operation["x-auth-modes"] = []
                operation["x-auth-invariant"] = auth_invariant
                continue
            if path.startswith("/api/v1/"):
                operation["security"] = [{"ApiKeyAuth": []}] + (
                    [{"BearerAuth": []}] if settings.auth_bearer_enabled else []
                )
                operation["x-auth-modes"] = active_auth_modes
                operation["x-auth-invariant"] = auth_invariant

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _custom_openapi

__all__ = [
    "app",
    "reset_rate_limits",
    "get_db",
    "validate_operational_invariants",
]
