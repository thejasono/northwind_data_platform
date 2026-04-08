from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field, condecimal, conint, validator

from .common import OffsetListResponseMetadata


class OrderItemCreate(BaseModel):
    product_id: int = Field(..., ge=1, example=42)
    quantity: conint(gt=0) = Field(..., example=2)
    unit_price: condecimal(gt=0) = Field(..., example="19.99")

    class Config:
        schema_extra = {
            "example": {
                "product_id": 42,
                "quantity": 2,
                "unit_price": "19.99",
            }
        }


class OrderCreate(BaseModel):
    customer_id: int = Field(..., ge=1, example=1001)
    status: str = Field(default="PENDING", example="PAID")
    order_ts: Optional[dt.datetime] = Field(default=None, example="2024-03-05T14:30:00")
    items: List[OrderItemCreate]

    @validator("order_ts", pre=True, always=True)
    def _default_order_ts(cls, value: Optional[dt.datetime]) -> dt.datetime:
        if value in (None, ""):
            return dt.datetime.now(dt.timezone.utc)
        if isinstance(value, str) and len(value) == 10:
            return dt.datetime.combine(
                dt.date.fromisoformat(value),
                dt.time.min,
                tzinfo=dt.timezone.utc,
            )
        return value

    class Config:
        schema_extra = {
            "example": {
                "customer_id": 1001,
                "status": "PAID",
                "order_ts": "2024-03-05T14:30:00",
                "items": [
                    {"product_id": 42, "quantity": 2, "unit_price": "19.99"},
                    {"product_id": 7, "quantity": 1, "unit_price": "12.50"},
                ],
            }
        }


class OrderItem(BaseModel):
    order_item_id: int = Field(..., example=501)
    product_id: int = Field(..., example=42)
    quantity: int = Field(..., example=2)
    unit_price: Decimal = Field(..., example="19.99")
    extended_price: Decimal = Field(..., example="39.98")

    class Config:
        orm_mode = True
        schema_extra = {
            "example": {
                "order_item_id": 501,
                "product_id": 42,
                "quantity": 2,
                "unit_price": "19.99",
                "extended_price": "39.98",
            }
        }


class Order(BaseModel):
    order_id: int = Field(..., example=1234)
    customer_id: int = Field(..., example=1001)
    status: str = Field(..., example="PAID")
    order_ts: dt.datetime = Field(..., example="2024-03-05T14:30:00")
    created_at: dt.datetime = Field(..., example="2024-03-05T14:30:05")
    updated_at: dt.datetime = Field(..., example="2024-03-05T14:30:05")
    items: List[OrderItem]

    class Config:
        orm_mode = True
        schema_extra = {
            "example": {
                "order_id": 1234,
                "customer_id": 1001,
                "status": "PAID",
                "order_ts": "2024-03-05T14:30:00",
                "created_at": "2024-03-05T14:30:05",
                "updated_at": "2024-03-05T14:30:05",
                "items": [
                    {
                        "order_item_id": 501,
                        "product_id": 42,
                        "quantity": 2,
                        "unit_price": "19.99",
                        "extended_price": "39.98",
                    }
                ],
            }
        }


class OrderListResponse(OffsetListResponseMetadata):
    results: List[Order]

    class Config:
        schema_extra = {
            "example": {
                "results": [
                    {
                        "order_id": 1234,
                        "customer_id": 1001,
                        "status": "PAID",
                        "order_ts": "2024-03-05T14:30:00",
                        "created_at": "2024-03-05T14:30:05",
                        "updated_at": "2024-03-05T14:30:05",
                        "items": [
                            {
                                "order_item_id": 501,
                                "product_id": 42,
                                "quantity": 2,
                                "unit_price": "19.99",
                                "extended_price": "39.98",
                            }
                        ],
                    }
                ],
                "limit": 50,
                "offset": 0,
                "total_count": 200,
                "next": 50,
                "prev": None,
            }
        }


class OrderStatusUpdate(BaseModel):
    status: str = Field(..., example="SHIPPED")
    cancellation_reason: str | None = Field(
        default=None, max_length=256, example="Customer requested cancellation"
    )
