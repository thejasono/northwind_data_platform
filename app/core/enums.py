from enum import Enum
from typing import Dict

# OrderStatus inherits from both str and Enum.
# Enum gives a fixed set of allowed, named values (only those members are valid).
# str makes each enum member behave like a normal string.
# That means:
#   - OrderStatus.PAID == "PAID" is True
#   - It JSON-serializes cleanly (already a string)
#   - It can be used in DB writes/comparisons without extra .value
# Invalid inputs (e.g., "PAIDED") raise ValueError when you call OrderStatus("PAIDED").


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    PAID = "PAID"
    SHIPPED = "SHIPPED"
    CANCELLED = "CANCELLED"


class InventoryMovementReason(str, Enum):
    ADJUSTMENT = "ADJUSTMENT"
    ORDER_SHIPMENT = "ORDER_SHIPMENT"
    SEED_RECEIPT = "SEED_RECEIPT"


VALID_STATUSES: Dict[OrderStatus, str] = {
    OrderStatus.PENDING: "Pending confirmation",
    OrderStatus.PAID: "Payment captured",
    OrderStatus.SHIPPED: "Shipped to customer",
    OrderStatus.CANCELLED: "Cancelled by customer or system",
}


__all__ = [
    "InventoryMovementReason",
    "OrderStatus",
    "VALID_STATUSES",
]
