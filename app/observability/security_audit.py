from __future__ import annotations

import logging
from enum import Enum
from typing import Any

from .context import get_request_id

logger = logging.getLogger("security_audit")


class EventType(str, Enum):
    AUTH_MISSING_KEY = "auth_missing_key"
    AUTH_INVALID_KEY = "auth_invalid_key"
    AUTH_INSUFFICIENT_SCOPE = "auth_insufficient_scope"
    PRIVILEGED_ACCESS_GRANTED = "privileged_access_granted"
    KEY_STORE_LOAD = "key_store_load"
    KEY_STORE_ROTATION = "key_store_rotation"
    API_KEY_CREATED = "api_key_created"
    API_KEY_ROTATED = "api_key_rotated"
    API_KEY_REVOKED = "api_key_revoked"
    API_KEY_USE_FAILURE = "api_key_use_failure"
    API_KEY_REVOCATION_EFFECTIVE = "api_key_revocation_effective"
    API_KEY_CACHE_REFRESH = "api_key_cache_refresh"
    ORDER_CREATE_SUCCESS = "order_create_success"
    ORDER_CREATE_FAILURE = "order_create_failure"
    INVENTORY_MOVEMENT_SUCCESS = "inventory_movement_success"
    INVENTORY_MOVEMENT_FAILURE = "inventory_movement_failure"
    IDEMPOTENCY_REPLAY = "idempotency_replay"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"


REQUIRED_FIELDS = {
    "outcome",
    "reason_code",
    "route",
    "method",
    "actor_type",
    "actor_id_or_role",
}

ALLOWED_OUTCOMES = {"allow", "deny", "degraded", "info"}
ALLOWED_ACTOR_TYPES = {"anonymous", "api_key", "bearer", "system"}

SENSITIVE_KEYS = {
    "authorization",
    "x-api-key",
    "api_key",
    "token",
    "secret",
    "password",
}


def _contains_sensitive_key(payload: dict[str, Any]) -> str | None:
    for key in payload:
        lowered = key.lower()
        if lowered in SENSITIVE_KEYS:
            return key
        if any(fragment in lowered for fragment in ("secret", "token", "password")):
            return key
    return None


def _validate_payload(fields: dict[str, Any]) -> None:
    missing = sorted(REQUIRED_FIELDS - set(fields.keys()))
    if missing:
        raise ValueError(
            f"missing required security audit fields: {', '.join(missing)}"
        )

    for field in REQUIRED_FIELDS:
        value = fields.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"security audit field `{field}` must be a non-empty string"
            )

    if fields["outcome"] not in ALLOWED_OUTCOMES:
        raise ValueError(
            f"invalid outcome `{fields['outcome']}`; allowed: {', '.join(sorted(ALLOWED_OUTCOMES))}"
        )

    if fields["actor_type"] not in ALLOWED_ACTOR_TYPES:
        raise ValueError(
            f"invalid actor_type `{fields['actor_type']}`; allowed: {', '.join(sorted(ALLOWED_ACTOR_TYPES))}"
        )

    sensitive_key = _contains_sensitive_key(fields)
    if sensitive_key:
        raise ValueError(
            f"security audit field must be redacted before logging: {sensitive_key}"
        )


def emit_security_audit_event(event_type: EventType, **fields: Any) -> dict[str, Any]:
    _validate_payload(fields)

    request_id = fields.get("request_id") or get_request_id() or "unknown"
    payload = {
        "event_type": event_type.value,
        "request_id": request_id,
        **fields,
    }
    logger.info("security_audit_event", extra={"security_audit": payload})
    return payload
