from __future__ import annotations

from dataclasses import dataclass

from .enums import OrderStatus


@dataclass(frozen=True)
class TransitionDecision:
    next_status: OrderStatus
    cancellation_reason: str | None


_ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING: {OrderStatus.PAID, OrderStatus.CANCELLED},
    OrderStatus.PAID: {OrderStatus.SHIPPED, OrderStatus.CANCELLED},
    OrderStatus.SHIPPED: set(),
    OrderStatus.CANCELLED: set(),
}


class InvalidOrderTransition(ValueError):
    pass


def validate_status_transition(
    current_status: OrderStatus,
    requested_status: OrderStatus,
    cancellation_reason: str | None,
) -> TransitionDecision:
    if requested_status == OrderStatus.CANCELLED and not cancellation_reason:
        raise InvalidOrderTransition(
            "Cancellation requires a non-empty cancellation_reason."
        )

    allowed = _ALLOWED_TRANSITIONS.get(current_status, set())
    if requested_status not in allowed:
        raise InvalidOrderTransition(
            f"Invalid transition {current_status.value} -> {requested_status.value}."
        )

    return TransitionDecision(
        next_status=requested_status, cancellation_reason=cancellation_reason
    )
