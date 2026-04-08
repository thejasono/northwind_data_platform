from fastapi import APIRouter, Depends, Query, Request, status
from ..core.config import settings
from ..core.list_sort import INVENTORY_LEVEL_SORT_WHITELIST
from ..observability.security_audit import EventType
from ..core.dependencies import get_db, idempotency_for_write
from .write_flow import WriteFlowConfig, run_route_write_flow
from .schemas.common import (
    ErrorResponse,
    build_paginated_list_response,
    normalize_list_sort,
)
from .schemas.inventory import (
    InventoryLevel,
    InventoryLevelListResponse,
    InventoryMovement,
    InventoryMovementCreate,
)

read_router = APIRouter()
write_router = APIRouter()

_INVENTORY_WRITE_FLOW_CONFIG = WriteFlowConfig(
    resource_type="inventory_movement",
    mutation_event_type="inventory_movement",
    success_event_type=EventType.INVENTORY_MOVEMENT_SUCCESS,
    failure_event_type=EventType.INVENTORY_MOVEMENT_FAILURE,
    success_reason_code="inventory_movement_recorded",
    failure_reason_code="inventory_movement_rejected",
)


@write_router.post(
    "/inventory/movements",
    response_model=InventoryMovement,
    status_code=201,
    summary="Record inventory movement",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Validation failure",
            "content": {
                "application/json": {
                    "example": {"detail": "delta_qty must be non-zero."}
                }
            },
        }
    },
)
def add_inventory_movement(
    payload: InventoryMovementCreate,
    request: Request,
    store=Depends(get_db),
    idem=Depends(idempotency_for_write),
) -> InventoryMovement:
    def _execute(movement_payload: InventoryMovementCreate) -> InventoryMovement:
        movement = store.add_inventory_movement(
            product_id=movement_payload.product_id,
            movement_ts=movement_payload.movement_ts,
            delta_qty=movement_payload.delta_qty,
            reason=movement_payload.reason,
        )
        return InventoryMovement(**movement.__dict__)

    return run_route_write_flow(
        payload=payload,
        request=request,
        store=store,
        idem=idem,
        config=_INVENTORY_WRITE_FLOW_CONFIG,
        execute=_execute,
        serialize_result=lambda movement: movement.dict(),
        resource_id=lambda movement: str(movement.movement_id),
    )



@read_router.get(
    "/inventory/levels",
    response_model=InventoryLevelListResponse,
    summary="Current inventory levels",
)
def get_inventory_levels(
    request: Request,
    limit: int = Query(
        default=settings.inventory_levels_pagination.default_limit,
        ge=1,
        le=settings.inventory_levels_pagination.max_limit,
    ),
    offset: int = Query(default=0, ge=0),
    product_id: int | None = Query(default=None, ge=1),
    min_quantity: int | None = Query(default=None),
    sort: str = Query(default="product_id"),
    store=Depends(get_db),
) -> InventoryLevelListResponse:
    sort_key = normalize_list_sort(
        sort=sort,
        whitelist=INVENTORY_LEVEL_SORT_WHITELIST,
        default_sort="product_id",
    )
    rows, total_count = store.list_inventory_levels(
        limit=limit,
        offset=offset,
        product_id=product_id,
        min_quantity=min_quantity,
        sort=sort_key,
        auth_context=request.state.auth_context,
    )
    results = [
        InventoryLevel(product_id=pid, quantity_on_hand=qty) for pid, qty in rows
    ]
    return build_paginated_list_response(
        limit=limit,
        offset=offset,
        total_count=total_count,
        results=results,
        response_model=InventoryLevelListResponse,
    )


