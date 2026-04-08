"""Canonical route composition and exports."""

from fastapi import APIRouter, Depends

from ..core.dependencies import require_api_key_from_policy
from .analytics import router as analytics_router
from .inventory import read_router as inventory_read_router
from .inventory import write_router as inventory_write_router
from .ops import public_router
from .ops import router as ops_router
from .orders import read_router as orders_read_router
from .orders import write_router as orders_write_router

read_router = APIRouter(dependencies=[Depends(require_api_key_from_policy)])
write_router = APIRouter(dependencies=[Depends(require_api_key_from_policy)])

read_router.include_router(ops_router)
read_router.include_router(orders_read_router)
read_router.include_router(inventory_read_router)
read_router.include_router(analytics_router)
write_router.include_router(orders_write_router)
write_router.include_router(inventory_write_router)

__all__ = ["public_router", "read_router", "write_router"]
