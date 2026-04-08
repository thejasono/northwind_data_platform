from __future__ import annotations

import base64
import datetime as dt
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class OrderCursor:
    order_ts: dt.datetime
    order_id: int
    direction: str
    issued_at: dt.datetime


class InvalidCursorError(ValueError):
    pass


def encode_order_cursor(*, order_ts: dt.datetime, order_id: int, direction: str) -> str:
    payload = {
        "order_ts": order_ts.isoformat(),
        "order_id": order_id,
        "direction": direction,
        "issued_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("utf-8")


def decode_order_cursor(token: str, *, ttl_seconds: int = 86400) -> OrderCursor:
    try:
        raw = base64.urlsafe_b64decode(token.encode("utf-8"))
        payload = json.loads(raw)
        order_ts = dt.datetime.fromisoformat(payload["order_ts"])
        issued_at = dt.datetime.fromisoformat(payload["issued_at"])
        cursor = OrderCursor(
            order_ts=order_ts,
            order_id=int(payload["order_id"]),
            direction=str(payload["direction"]),
            issued_at=issued_at,
        )
    except Exception as exc:  # noqa: BLE001
        raise InvalidCursorError("Malformed cursor.") from exc

    now = dt.datetime.now(dt.timezone.utc)
    if cursor.issued_at.tzinfo is None:
        raise InvalidCursorError("Malformed cursor.")
    if (now - cursor.issued_at).total_seconds() > ttl_seconds:
        raise InvalidCursorError("Cursor has expired.")
    if cursor.direction not in {"next", "prev"}:
        raise InvalidCursorError("Malformed cursor.")
    return cursor
