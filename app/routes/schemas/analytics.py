from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field

from .common import OffsetListResponseMetadata


class DailyRevenueMetric(BaseModel):
    date: dt.date = Field(..., example="2024-03-01")
    revenue: Decimal = Field(..., example="10245.50")

    class Config:
        schema_extra = {"example": {"date": "2024-03-01", "revenue": "10245.50"}}


class CohortRetentionMetric(BaseModel):
    cohort_month: str = Field(..., example="2024-01")
    activity_month: str = Field(..., example="2024-02")
    active_customers: int = Field(..., example=120)
    orders_placed: int = Field(..., example=245)
    revenue: Decimal = Field(..., example="15234.50")
    retention_rate: float = Field(..., example=0.82)

    class Config:
        schema_extra = {
            "example": {
                "cohort_month": "2024-01",
                "activity_month": "2024-02",
                "active_customers": 120,
                "orders_placed": 245,
                "revenue": "15234.50",
                "retention_rate": 0.82,
            }
        }


class DailyRevenueMetricListResponse(OffsetListResponseMetadata):
    results: List[DailyRevenueMetric]


class CohortRetentionMetricListResponse(OffsetListResponseMetadata):
    results: List[CohortRetentionMetric]


class PipelineRun(BaseModel):
    run_id: str = Field(..., example="2024-03-10-run-01")
    run_date: dt.date = Field(..., example="2024-03-10")
    status: str = Field(..., example="SUCCESS")
    run_ts: dt.datetime = Field(..., example="2024-03-10T02:00:00")
    started_at: dt.datetime = Field(..., example="2024-03-10T02:00:05")
    finished_at: Optional[dt.datetime] = Field(
        default=None, example="2024-03-10T02:05:45"
    )
    rows_loaded: Optional[dict] = Field(
        default=None, example={"orders": 120, "order_items": 350}
    )
    row_counts: Optional[dict] = Field(
        default=None, example={"agg_daily_revenue": 90, "agg_inventory_risk": 42}
    )
    dbt_status: Optional[str] = Field(default=None, example="SUCCESS")
    error: Optional[str] = Field(default=None, example=None)
    run_duration_ms: Optional[int] = Field(default=None, example=340123)
    trace_id: Optional[str] = Field(default=None, example="4e9c4c90c87f4a8e")
    span_id: Optional[str] = Field(default=None, example="78b9d6ef2b19a8ad")

    class Config:
        orm_mode = True
        schema_extra = {
            "example": {
                "run_id": "2024-03-10-run-01",
                "run_date": "2024-03-10",
                "status": "SUCCESS",
                "run_ts": "2024-03-10T02:00:00",
                "started_at": "2024-03-10T02:00:05",
                "finished_at": "2024-03-10T02:05:45",
                "rows_loaded": {"orders": 120, "order_items": 350},
                "row_counts": {"agg_daily_revenue": 90, "agg_inventory_risk": 42},
                "dbt_status": "SUCCESS",
                "error": None,
                "run_duration_ms": 340123,
                "trace_id": "4e9c4c90c87f4a8e",
                "span_id": "78b9d6ef2b19a8ad",
            }
        }


class PipelineRunListResponse(OffsetListResponseMetadata):
    results: List[PipelineRun]

    class Config:
        schema_extra = {
            "example": {
                "results": [
                    {
                        "run_id": "2024-03-10-run-01",
                        "run_date": "2024-03-10",
                        "status": "SUCCESS",
                        "run_ts": "2024-03-10T02:00:00",
                        "started_at": "2024-03-10T02:00:05",
                        "finished_at": "2024-03-10T02:05:45",
                        "rows_loaded": {"orders": 120, "order_items": 350},
                        "row_counts": {
                            "agg_daily_revenue": 90,
                            "agg_inventory_risk": 42,
                        },
                        "dbt_status": "SUCCESS",
                        "error": None,
                        "run_duration_ms": 340123,
                        "trace_id": "4e9c4c90c87f4a8e",
                        "span_id": "78b9d6ef2b19a8ad",
                    }
                ],
                "limit": 20,
                "offset": 0,
                "total_count": 150,
                "next": 20,
                "prev": None,
            }
        }
