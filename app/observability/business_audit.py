from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from app.observability.context import get_request_id


@dataclass(frozen=True)
class BusinessMutationEvent:
    event_id: str
    event_type: str
    actor_type: str
    actor_id: str
    route: str
    method: str
    request_id: str
    payload_hash: str | None
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    outcome: str
    timestamp: str


def build_mutation_event(
    *,
    event_type: str,
    actor_type: str,
    actor_id: str,
    route: str,
    method: str,
    outcome: str,
    request_id: str | None = None,
    payload: dict[str, Any] | None = None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
) -> BusinessMutationEvent:
    encoded_payload = None
    if payload is not None:
        encoded_payload = json.dumps(
            payload, sort_keys=True, default=str, separators=(",", ":")
        )

    return BusinessMutationEvent(
        event_id=str(uuid.uuid4()),
        event_type=event_type,
        actor_type=actor_type,
        actor_id=actor_id,
        route=route,
        method=method.upper(),
        request_id=request_id or get_request_id() or "unknown",
        payload_hash=(
            hashlib.sha256(encoded_payload.encode("utf-8")).hexdigest()
            if encoded_payload is not None
            else None
        ),
        before_state=before_state,
        after_state=after_state,
        outcome=outcome,
        timestamp=dt.datetime.now(dt.timezone.utc).isoformat(),
    )
