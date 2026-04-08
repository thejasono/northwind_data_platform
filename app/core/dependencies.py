from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import Header, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from ..auth import APIKeyStore, AuthContext, BearerTokenValidator
from ..contracts.api_contract import get_policy_for_request
from ..core.config import settings
from ..db import db
from ..observability import redact_headers
from ..observability.incident_metrics import record_auth_failure
from ..observability.security_audit import EventType, emit_security_audit_event

logger = logging.getLogger(__name__)

_api_key_store = APIKeyStore(settings)
_bearer_validator = BearerTokenValidator(settings)
_api_key_scheme = APIKeyHeader(name="X-API-Key", auto_error=False)
_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class IdempotencyRequest:
    key: str


def require_api_key(required_scope: str | None = "read"):
    async def dependency(
        request: Request,
        x_api_key: str | None = Security(_api_key_scheme),
        bearer: HTTPAuthorizationCredentials | None = Security(_bearer_scheme),
    ) -> AuthContext:
        cached: AuthContext | None = getattr(request.state, "auth_context", None)
        if cached and (required_scope is None or required_scope in cached.scopes):
            return cached

        auth_context: AuthContext | None = None
        if x_api_key:
            auth_context = _api_key_store.authenticate(x_api_key)
            if not auth_context:
                emit_security_audit_event(
                    EventType.AUTH_INVALID_KEY,
                    outcome="deny",
                    reason_code="invalid_api_key",
                    route=request.url.path,
                    method=request.method,
                    actor_type="api_key",
                    actor_id_or_role="unknown",
                    transport_headers=redact_headers({"x-api-key": x_api_key}),
                )
        if not auth_context and bearer:
            if settings.auth_bearer_enabled:
                try:
                    auth_context = _bearer_validator.authenticate(bearer.credentials)
                except HTTPException:
                    emit_security_audit_event(
                        EventType.AUTH_INVALID_KEY,
                        outcome="deny",
                        reason_code="invalid_bearer",
                        route=request.url.path,
                        method=request.method,
                        actor_type="bearer",
                        actor_id_or_role="unknown",
                        transport_headers=redact_headers(
                            {"authorization": "Bearer ***"}
                        ),
                    )
                    raise
            else:
                record_auth_failure("missing_or_invalid_credentials", request.url.path)
                emit_security_audit_event(
                    EventType.AUTH_INVALID_KEY,
                    outcome="deny",
                    reason_code="bearer_disabled",
                    route=request.url.path,
                    method=request.method,
                    actor_type="bearer",
                    actor_id_or_role="unknown",
                    transport_headers=redact_headers({"authorization": "Bearer ***"}),
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=(
                        "Bearer authentication is disabled. Use X-API-Key credentials."
                    ),
                )
        if not auth_context:
            record_auth_failure("missing_or_invalid_credentials", request.url.path)
            if bearer:
                emit_security_audit_event(
                    EventType.AUTH_MISSING_KEY,
                    outcome="deny",
                    reason_code="missing_bearer_credentials",
                    route=request.url.path,
                    method=request.method,
                    actor_type="anonymous",
                    actor_id_or_role="anonymous",
                    transport_headers=redact_headers(
                        {"x-api-key": x_api_key or "", "authorization": "Bearer ***"}
                    ),
                )
            else:
                emit_security_audit_event(
                    EventType.AUTH_MISSING_KEY,
                    outcome="deny",
                    reason_code="missing_credentials",
                    route=request.url.path,
                    method=request.method,
                    actor_type="anonymous",
                    actor_id_or_role="anonymous",
                    transport_headers=redact_headers(
                        {"x-api-key": x_api_key or "", "authorization": ""}
                    ),
                )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API key.",
            )

        if required_scope and required_scope not in auth_context.scopes:
            record_auth_failure("insufficient_scope", request.url.path)
            emit_security_audit_event(
                EventType.AUTH_INSUFFICIENT_SCOPE,
                outcome="deny",
                reason_code="insufficient_scope",
                route=request.url.path,
                method=request.method,
                actor_type=auth_context.principal_type,
                actor_id_or_role=auth_context.role,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient scope for requested operation.",
            )

        request.state.api_key = auth_context.provided_key
        request.state.api_key_role = auth_context.role
        request.state.api_key_scopes = sorted(auth_context.scopes)
        request.state.auth_context = auth_context
        return auth_context

    return dependency


async def require_api_key_from_policy(
    request: Request,
    x_api_key: str | None = Security(_api_key_scheme),
    bearer: HTTPAuthorizationCredentials | None = Security(_bearer_scheme),
) -> AuthContext | None:
    policy = get_policy_for_request(request)
    required_scope = (
        None
        if policy is None or policy.required_scope == "none"
        else policy.required_scope
    )
    return await require_api_key(required_scope)(request, x_api_key, bearer)


async def idempotency_for_write(
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> IdempotencyRequest | None:
    if not settings.idempotency_enabled:
        return None
    if not idempotency_key:
        if settings.idempotency_enforce:
            raise HTTPException(
                status_code=400, detail="Idempotency-Key header is required."
            )
        return None

    normalized_key = idempotency_key.strip()
    if not normalized_key:
        raise HTTPException(
            status_code=400, detail="Idempotency-Key header must not be empty."
        )

    return IdempotencyRequest(key=normalized_key)


def api_key_store() -> APIKeyStore:
    return _api_key_store


def get_db():
    return db
