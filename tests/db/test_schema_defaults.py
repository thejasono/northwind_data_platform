import datetime as dt

from app.routes.schemas.inventory import InventoryMovementCreate
from app.routes.schemas.orders import OrderCreate


def test_order_create_defaults_to_timezone_aware_utc_order_ts():
    payload = {
        "customer_id": 1,
        "status": "PENDING",
        "items": [{"product_id": 1, "quantity": 1, "unit_price": "9.99"}],
    }
    model = OrderCreate(**payload)

    assert model.order_ts.tzinfo is not None
    assert model.order_ts.utcoffset() == dt.timedelta(0)


def test_inventory_movement_defaults_to_timezone_aware_utc_movement_ts():
    payload = {
        "product_id": 1,
        "delta_qty": 1,
        "reason": "ADJUSTMENT",
    }
    model = InventoryMovementCreate(**payload)

    assert model.movement_ts.tzinfo is not None
    assert model.movement_ts.utcoffset() == dt.timedelta(0)
