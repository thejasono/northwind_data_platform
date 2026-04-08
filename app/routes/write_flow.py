from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from fastapi import HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from ..core.payload_hash import hash_payload
from ..core.config import settings
from ..observability.business_audit import build_mutation_event
from ..observability.security_audit import EventType, emit_security_audit_event

ResultT = TypeVar("ResultT")
PayloadT = TypeVar("PayloadT")


@dataclass(frozen=True)
class WriteFlowConfig:
    resource_type: str
    mutation_event_type: str
    success_event_type: EventType
    failure_event_type: EventType
    conflict_event_type: EventType = EventType.IDEMPOTENCY_CONFLICT
    replay_event_type: EventType = EventType.IDEMPOTENCY_REPLAY
    success_reason_code: str = "created"
    failure_reason_code: str = "write_rejected"
    conflict_reason_code: str = "idempotency_hash_mismatch"
    replay_reason_code: str = "idempotency_replay"
    success_status_code: int = 201


def emit_mutation_audit(
    *,
    store,
    event_type: str,
    request: Request,
    auth_context,
    outcome: str,
    payload: dict[str, Any],
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
) -> None:
    if not settings.mutation_audit_enabled:
        return
    event = build_mutation_event(
        event_type=event_type,
        actor_type=auth_context.principal_type,
        actor_id=auth_context.principal_id,
        route=request.url.path,
        method=request.method,
        request_id=request.headers.get("X-Request-ID"),
        payload=payload,
        before_state=before_state,
        after_state=after_state,
        outcome=outcome,
    )
    store.append_business_mutation_audit_event(
        event_id=event.event_id,
        event_type=event.event_type,
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        route=event.route,
        method=event.method,
        request_id=event.request_id,
        payload_hash=event.payload_hash,
        before_state=event.before_state,
        after_state=event.after_state,
        outcome=event.outcome,
    )


def run_idempotent_write_flow(
    *,
    payload: dict[str, Any],
    request: Request,
    store,
    idem,
    config: WriteFlowConfig,
    execute: Callable[[], ResultT],
    serialize_result: Callable[[ResultT], dict[str, Any]],
    resource_id: Callable[[ResultT], str],
) -> ResultT | JSONResponse:
    auth_context = request.state.auth_context
    request_hash = hash_payload(payload)

    if idem:
        existing = store.get_idempotency_record(
            principal_id=auth_context.principal_id,
            route=request.url.path,
            idempotency_key=idem.key,
        )
        if existing and existing.request_hash != request_hash:
            emit_mutation_audit(
                store=store,
                event_type="idempotency_conflict",
                request=request,
                auth_context=auth_context,
                outcome="deny",
                payload=payload,
            )
            emit_security_audit_event(
                config.conflict_event_type,
                outcome="deny",
                reason_code=config.conflict_reason_code,
                route=request.url.path,
                method=request.method,
                actor_type=auth_context.principal_type,
                actor_id_or_role=auth_context.principal_id,
                request_id=request.headers.get("X-Request-ID"),
                resource_type=config.resource_type,
                outcome_resource_id="unknown",
            )
            raise HTTPException(
                status_code=409, detail="Idempotency-Key reuse conflict."
            )
        if existing:
            emit_mutation_audit(
                store=store,
                event_type="idempotency_replay",
                request=request,
                auth_context=auth_context,
                outcome="allow",
                payload=payload,
                after_state=existing.response_payload,
            )
            emit_security_audit_event(
                config.replay_event_type,
                outcome="allow",
                reason_code=config.replay_reason_code,
                route=request.url.path,
                method=request.method,
                actor_type=auth_context.principal_type,
                actor_id_or_role=auth_context.principal_id,
                request_id=request.headers.get("X-Request-ID"),
                resource_type=config.resource_type,
                outcome_resource_id="unknown",
            )
            return JSONResponse(
                status_code=existing.status_code,
                content=jsonable_encoder(existing.response_payload),
            )

    try:
        result = execute()
    except HTTPException:
        emit_mutation_audit(
            store=store,
            event_type=config.mutation_event_type,
            request=request,
            auth_context=auth_context,
            outcome="deny",
            payload=payload,
        )
        emit_security_audit_event(
            config.failure_event_type,
            outcome="deny",
            reason_code=config.failure_reason_code,
            route=request.url.path,
            method=request.method,
            actor_type=auth_context.principal_type,
            actor_id_or_role=auth_context.principal_id,
            request_id=request.headers.get("X-Request-ID"),
            resource_type=config.resource_type,
            outcome_resource_id="unknown",
        )
        raise

    serialized = serialize_result(result)
    if idem:
        store.save_idempotency_record(
            principal_id=auth_context.principal_id,
            route=request.url.path,
            idempotency_key=idem.key,
            request_hash=request_hash,
            status_code=config.success_status_code,
            response_payload=serialized,
            ttl_hours=settings.idempotency_ttl_hours,
        )

    emit_security_audit_event(
        config.success_event_type,
        outcome="allow",
        reason_code=config.success_reason_code,
        route=request.url.path,
        method=request.method,
        actor_type=auth_context.principal_type,
        actor_id_or_role=auth_context.principal_id,
        request_id=request.headers.get("X-Request-ID"),
        resource_type=config.resource_type,
        outcome_resource_id=resource_id(result),
    )
    emit_mutation_audit(
        store=store,
        event_type=config.mutation_event_type,
        request=request,
        auth_context=auth_context,
        outcome="allow",
        payload=payload,
        after_state=serialized,
    )
    return result


def run_route_write_flow(
    *,
    payload: PayloadT | dict[str, Any],
    request: Request,
    store,
    idem,
    config: WriteFlowConfig,
    execute: Callable[[PayloadT | dict[str, Any]], ResultT],
    serialize_result: Callable[[ResultT], dict[str, Any]],
    resource_id: Callable[[ResultT], str],
) -> ResultT | JSONResponse:
    if isinstance(payload, dict):
        payload_data = payload
    elif hasattr(payload, "model_dump"):
        payload_data = payload.model_dump()
    elif hasattr(payload, "dict"):
        payload_data = payload.dict()
    else:
        raise TypeError("payload must be a dict or expose model_dump()/dict().")

    return run_idempotent_write_flow(
        payload=payload_data,
        request=request,
        store=store,
        idem=idem,
        config=config,
        execute=lambda: execute(payload),
        serialize_result=serialize_result,
        resource_id=resource_id,
    )
