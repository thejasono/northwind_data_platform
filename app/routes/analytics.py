from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..core.config import settings
from ..core.list_sort import (
    COHORT_RETENTION_SORT_WHITELIST,
    DAILY_REVENUE_SORT_WHITELIST,
    INVENTORY_RISK_SORT_WHITELIST,
    PIPELINE_RUN_SORT_WHITELIST,
)
from ..core.dependencies import get_db
from .schemas.analytics import (
    CohortRetentionMetric,
    CohortRetentionMetricListResponse,
    DailyRevenueMetric,
    DailyRevenueMetricListResponse,
    PipelineRun,
    PipelineRunListResponse,
)
from .schemas.common import build_paginated_list_response, normalize_list_sort
from .schemas.inventory import InventoryRiskMetric, InventoryRiskMetricListResponse

router = APIRouter()


@router.get(
    "/analytics/daily-revenue",
    response_model=DailyRevenueMetricListResponse,
    summary="Precomputed daily revenue analytics",
)
def get_daily_revenue(
    request: Request,
    date_from: dt.date = Query(..., alias="from"),
    date_to: dt.date = Query(..., alias="to"),
    limit: int = Query(
        default=settings.pagination.default_limit,
        ge=1,
        le=max(settings.pagination.max_limit, 500),
    ),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="date"),
    store=Depends(get_db),
) -> DailyRevenueMetricListResponse:
    sort_key = normalize_list_sort(
        sort=sort, whitelist=DAILY_REVENUE_SORT_WHITELIST, default_sort="date"
    )
    data, total_count = store.get_daily_revenue(
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
        sort=sort_key,
        auth_context=request.state.auth_context,
    )
    results = [
        DailyRevenueMetric(date=dt.date.fromisoformat(day), revenue=value)
        for day, value in data.items()
    ]
    return build_paginated_list_response(
        limit=limit,
        offset=offset,
        total_count=total_count,
        results=results,
        response_model=DailyRevenueMetricListResponse,
    )


@router.get(
    "/analytics/cohort-retention",
    response_model=CohortRetentionMetricListResponse,
    summary="Precomputed cohort retention analytics",
)
def get_cohort_retention(
    request: Request,
    cohort_month: str,
    limit: int = Query(
        default=settings.pagination.default_limit,
        ge=1,
        le=max(settings.pagination.max_limit, 500),
    ),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="activity_month"),
    store=Depends(get_db),
) -> CohortRetentionMetricListResponse:
    sort_key = normalize_list_sort(
        sort=sort,
        whitelist=COHORT_RETENTION_SORT_WHITELIST,
        default_sort="activity_month",
    )
    try:
        data, total_count = store.get_cohort_retention(
            cohort_month,
            limit=limit,
            offset=offset,
            sort=sort_key,
            auth_context=request.state.auth_context,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid cohort_month; expected YYYY-MM",
        ) from exc
    results = [CohortRetentionMetric(**record) for record in data]
    return build_paginated_list_response(
        limit=limit,
        offset=offset,
        total_count=total_count,
        results=results,
        response_model=CohortRetentionMetricListResponse,
    )


@router.get(
    "/analytics/inventory-risk",
    response_model=InventoryRiskMetricListResponse,
    summary="Precomputed inventory risk analytics",
)
def get_inventory_risk(
    request: Request,
    as_of: dt.date,
    limit: int = Query(
        default=settings.pagination.default_limit,
        ge=1,
        le=max(settings.pagination.max_limit, 500),
    ),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="product_id"),
    store=Depends(get_db),
) -> InventoryRiskMetricListResponse:
    sort_key = normalize_list_sort(
        sort=sort, whitelist=INVENTORY_RISK_SORT_WHITELIST, default_sort="product_id"
    )
    data, total_count = store.get_inventory_risk(
        as_of,
        limit=limit,
        offset=offset,
        sort=sort_key,
        auth_context=request.state.auth_context,
    )
    results = [InventoryRiskMetric(**record) for record in data]
    return build_paginated_list_response(
        limit=limit,
        offset=offset,
        total_count=total_count,
        results=results,
        response_model=InventoryRiskMetricListResponse,
    )


@router.get(
    "/pipeline/runs",
    response_model=PipelineRunListResponse,
    summary="Recent pipeline runs and analytics telemetry summaries",
)
def list_pipeline_runs(
    limit: int = Query(
        default=settings.pagination.default_limit,
        ge=1,
        le=max(settings.pagination.max_limit, 500),
    ),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="run_ts"),
    store=Depends(get_db),
) -> PipelineRunListResponse:
    sort_key = normalize_list_sort(
        sort=sort, whitelist=PIPELINE_RUN_SORT_WHITELIST, default_sort="run_ts"
    )
    runs, total_count = store.recent_pipeline_runs(
        limit=limit,
        offset=offset,
        sort=sort_key,
    )
    return build_paginated_list_response(
        limit=limit,
        offset=offset,
        total_count=total_count,
        results=[PipelineRun(**run) for run in runs],
        response_model=PipelineRunListResponse,
    )
