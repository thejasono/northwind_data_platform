from __future__ import annotations

from fastapi import HTTPException
from fastapi import status as http_status

from app.auth.models import AuthContext
from app.observability.security_audit import EventType, emit_security_audit_event

_PRIVILEGED_ROLES = {"internal", "system", "admin"}
_PRIVILEGED_PRINCIPAL_TYPES = {"system"}


def is_privileged_principal(auth_context: AuthContext) -> bool:
    if auth_context.principal_type in _PRIVILEGED_PRINCIPAL_TYPES:
        return True
    return auth_context.role.lower() in _PRIVILEGED_ROLES


def enforce_scoped_customer_access(
    *,
    auth_context: AuthContext | None,
    customer_id: int,
    route: str,
    action: str,
) -> None:
    if not auth_context:
        _emit_decision(
            auth_context=None,
            route=route,
            action=action,
            outcome="deny",
            reason_code="customer_scope_missing_context_denied",
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "code": "insufficient_scope",
                "message": "Authenticated tenant context is required.",
            },
        )

    if auth_context.allowed_customer_ids is None:
        if is_privileged_principal(auth_context):
            _emit_decision(
                auth_context=auth_context,
                route=route,
                action=action,
                outcome="allow",
                reason_code="customer_scope_unconstrained_privileged_allow",
            )
            return

        _emit_decision(
            auth_context=auth_context,
            route=route,
            action=action,
            outcome="deny",
            reason_code="customer_scope_unconstrained_denied",
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "code": "insufficient_scope",
                "message": "External principals must include explicit customer scope.",
            },
        )
        return

    if customer_id not in auth_context.allowed_customer_ids:
        _emit_decision(
            auth_context=auth_context,
            route=route,
            action=action,
            outcome="deny",
            reason_code="customer_scope_constrained_denied",
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "code": "insufficient_scope",
                "message": "Resource access denied for requested customer.",
            },
        )

    _emit_decision(
        auth_context=auth_context,
        route=route,
        action=action,
        outcome="allow",
        reason_code="customer_scope_constrained_allow",
    )


def enforce_global_customer_derived_read_access(
    *,
    auth_context: AuthContext | None,
    route: str,
    action: str,
) -> None:
    if not auth_context:
        _emit_decision(
            auth_context=None,
            route=route,
            action=action,
            outcome="deny",
            reason_code="customer_scope_missing_context_denied",
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "code": "insufficient_scope",
                "message": "Authenticated tenant context is required.",
            },
        )

    if is_privileged_principal(auth_context):
        _emit_decision(
            auth_context=auth_context,
            route=route,
            action=action,
            outcome="allow",
            reason_code="global_customer_dataset_privileged_allow",
        )
        return

    if auth_context.allowed_customer_ids:
        _emit_decision(
            auth_context=auth_context,
            route=route,
            action=action,
            outcome="deny",
            reason_code="global_customer_dataset_external_denied",
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "code": "insufficient_scope",
                "message": "This endpoint serves cross-customer aggregates and requires internal/system principal.",
            },
        )

    _emit_decision(
        auth_context=auth_context,
        route=route,
        action=action,
        outcome="deny",
        reason_code="customer_scope_unconstrained_denied",
    )
    raise HTTPException(
        status_code=http_status.HTTP_403_FORBIDDEN,
        detail={
            "code": "insufficient_scope",
            "message": "External principals must include explicit customer scope.",
        },
    )


def _emit_decision(
    *,
    auth_context: AuthContext | None,
    route: str,
    action: str,
    outcome: str,
    reason_code: str,
) -> None:
    actor_type = auth_context.principal_type if auth_context else "system"
    actor_id = auth_context.principal_id if auth_context else "system"
    emit_security_audit_event(
        EventType.PRIVILEGED_ACCESS_GRANTED,
        outcome=outcome,
        reason_code=reason_code,
        route=route,
        method=action.upper(),
        actor_type=actor_type,
        actor_id_or_role=actor_id,
    )
