from __future__ import annotations

import datetime as dt
from typing import Optional

from pydantic import BaseModel, Field, validator

from app.core.enums import InventoryMovementReason

from .common import OffsetListResponseMetadata


class InventoryMovementCreate(BaseModel):
    product_id: int = Field(..., ge=1, example=10)
    movement_ts: Optional[dt.datetime] = Field(
        default=None, example="2024-03-10T09:00:00"
    )
    delta_qty: int = Field(..., example=-3)
    reason: InventoryMovementReason = Field(
        ..., example=InventoryMovementReason.ADJUSTMENT
    )

    @validator("movement_ts", pre=True, always=True)
    def _default_movement_ts(cls, value: Optional[dt.datetime]) -> dt.datetime:
        if value in (None, ""):
            return dt.datetime.now(dt.timezone.utc)
        if isinstance(value, str) and len(value) == 10:
            return dt.datetime.combine(
                dt.date.fromisoformat(value),
                dt.time.min,
                tzinfo=dt.timezone.utc,
            )
        return value

    @validator("delta_qty")
    def _non_zero_delta(cls, value: int) -> int:
        if value == 0:
            raise ValueError("delta_qty must be non-zero")
        return value

    class Config:
        schema_extra = {
            "example": {
                "product_id": 10,
                "movement_ts": "2024-03-10T09:00:00",
                "delta_qty": -3,
                "reason": "Returned item restock",
            }
        }


class InventoryMovement(BaseModel):
    movement_id: int = Field(..., example=9001)
    product_id: int = Field(..., example=10)
    movement_ts: dt.datetime = Field(..., example="2024-03-10T09:00:00")
    delta_qty: int = Field(..., example=-3)
    reason: str = Field(..., example="Returned item restock")

    class Config:
        schema_extra = {
            "example": {
                "movement_id": 9001,
                "product_id": 10,
                "movement_ts": "2024-03-10T09:00:00",
                "delta_qty": -3,
                "reason": "Returned item restock",
            }
        }


class InventoryLevel(BaseModel):
    product_id: int = Field(..., example=10)
    quantity_on_hand: int = Field(..., example=125)

    class Config:
        schema_extra = {"example": {"product_id": 10, "quantity_on_hand": 125}}


class InventoryLevelListResponse(OffsetListResponseMetadata):
    results: list[InventoryLevel]


class InventoryRiskMetric(BaseModel):
    product_id: int = Field(..., example=10)
    as_of: dt.date = Field(..., example="2024-03-15")
    risk_score: float = Field(..., example=0.71)
    running_balance: int = Field(..., example=42)

    class Config:
        schema_extra = {
            "example": {
                "product_id": 10,
                "as_of": "2024-03-15",
                "risk_score": 0.71,
                "running_balance": 42,
            }
        }


class InventoryRiskMetricListResponse(OffsetListResponseMetadata):
    results: list[InventoryRiskMetric]
