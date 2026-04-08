from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import List

from app.core.enums import InventoryMovementReason, OrderStatus


@dataclass
class OrderItemRecord:
    order_item_id: int
    product_id: int
    quantity: int
    unit_price: Decimal

    @property
    def extended_price(self) -> Decimal:
        return self.unit_price * self.quantity


@dataclass
class OrderRecord:
    order_id: int
    customer_id: int
    status: OrderStatus
    order_ts: dt.datetime
    created_at: dt.datetime
    updated_at: dt.datetime
    version: int
    items: List[OrderItemRecord] = field(default_factory=list)


@dataclass
class InventoryMovementRecord:
    movement_id: int
    product_id: int
    movement_ts: dt.datetime
    delta_qty: int
    reason: InventoryMovementReason


@dataclass
class IdempotencyRecord:
    principal_id: str
    route: str
    idempotency_key: str
    request_hash: str
    status_code: int
    response_payload: dict
    created_at: dt.datetime
    expires_at: dt.datetime


@dataclass(frozen=True)
class BusinessAuditEventRecord:
    event_id: str
    event_type: str
    actor_type: str
    actor_id: str
    route: str
    method: str
    request_id: str
    payload_hash: str | None
    before_state: dict | None
    after_state: dict | None
    outcome: str
    created_at: dt.datetime
