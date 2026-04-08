from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends, Response

from ..contracts.api_contract import serialize_policy_registry
from ..core.config import settings
from ..lifecycle import readiness_payload_async
from ..lifecycle import runtime as lifecycle_runtime
from ..core.dependencies import get_db

router = APIRouter()
public_router = APIRouter()


@public_router.get("/health", summary="Liveness probe")
def health() -> dict:
    return {"status": "ok", "timestamp": dt.datetime.now(dt.timezone.utc).isoformat()}


@public_router.get("/ready", summary="Readiness probe")
async def ready(response: Response, store=Depends(get_db)) -> dict:
    return await readiness_payload_async(
        store,
        downstream_check=lifecycle_runtime.default_downstream_check,
        response=response,
    )


@router.get("/protected/ping", summary="Authenticated ping")
def protected_ping() -> dict:
    return {"status": "ok"}


@router.get("/system/contract", summary="Runtime API contract")
def get_runtime_contract() -> dict[str, Any]:
    return {
        "routes": serialize_policy_registry(),
        "invariants": {
            "migration_timeout_seconds": settings.migration_timeout_seconds,
            "rate_limit_window_seconds": settings.rate_limit_window_seconds,
            "readiness_downstream_timeout_seconds": settings.readiness_downstream_timeout_seconds,
        },
    }
