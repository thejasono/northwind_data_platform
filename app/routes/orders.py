from __future__ import annotations

import datetime as dt
import hashlib

from psycopg2 import errors as pg_errors

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)

from ..core.config import settings
from ..core.cursor_pagination import (
    InvalidCursorError,
    decode_order_cursor,
    encode_order_cursor,
)
from ..core.enums import OrderStatus
from ..core.list_sort import ORDER_SORT_WHITELIST
from ..core.order_lifecycle import InvalidOrderTransition, validate_status_transition
from ..observability.security_audit import EventType
from ..core.dependencies import get_db, idempotency_for_write
from .write_flow import WriteFlowConfig, run_route_write_flow
from .schemas.common import (
    ErrorResponse,
    build_paginated_list_response,
    normalize_list_sort,
)
from .schemas.orders import (
    Order,
    OrderCreate,
    OrderItem,
    OrderListResponse,
    OrderStatusUpdate,
)

read_router = APIRouter()
write_router = APIRouter()

_ORDER_WRITE_FLOW_CONFIG = WriteFlowConfig(
    resource_type="order",
    mutation_event_type="order_create",
    success_event_type=EventType.ORDER_CREATE_SUCCESS,
    failure_event_type=EventType.ORDER_CREATE_FAILURE,
    success_reason_code="order_created",
    failure_reason_code="order_create_rejected",
)

_ORDER_PATCH_WRITE_FLOW_CONFIG = WriteFlowConfig(
    resource_type="order",
    mutation_event_type="order_status_update",
    success_event_type=EventType.ORDER_CREATE_SUCCESS,
    failure_event_type=EventType.ORDER_CREATE_FAILURE,
    success_reason_code="order_status_updated",
    failure_reason_code="order_status_update_rejected",
    success_status_code=200,
)


@write_router.post(
    "/orders",
    response_model=Order,
    status_code=201,
    summary="Create order",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Validation failure",
            "content": {
                "application/json": {
                    "example": {"detail": "Order must contain at least one item."}
                }
            },
        }
    },
)
def create_order(
    payload: OrderCreate,
    request: Request,
    store=Depends(get_db),
    idem=Depends(idempotency_for_write),
) -> Order:
    def _execute(order_payload: OrderCreate) -> Order:
        order_kwargs = {
            "customer_id": order_payload.customer_id,
            "order_ts": order_payload.order_ts,
            "items": [item.dict() for item in order_payload.items],
            "auth_context": request.state.auth_context,
        }
        try:
            order_record = store.create_order(order_status=order_payload.status, **order_kwargs)
        except pg_errors.ForeignKeyViolation as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Order references a customer or product that does not exist.",
            ) from exc
        return _serialize_order(order_record)

    return run_route_write_flow(
        payload=payload,
        request=request,
        store=store,
        idem=idem,
        config=_ORDER_WRITE_FLOW_CONFIG,
        execute=_execute,
        serialize_result=lambda order: order.dict(),
        resource_id=lambda order: str(order.order_id),
    )


@read_router.get(
    "/orders",
    response_model=OrderListResponse,
    summary="List orders with pagination",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Invalid filters",
        }
    },
)
def list_orders(
    request: Request,
    limit: int = Query(
        default=settings.pagination.default_limit,
        ge=1,
        le=settings.pagination.max_limit,
    ),
    offset: int = Query(default=0, ge=0),
    cursor: str | None = Query(default=None),
    date_from: dt.datetime | None = Query(default=None),
    date_to: dt.datetime | None = Query(default=None),
    customer_id: int | None = Query(default=None, ge=1),
    status: OrderStatus | None = Query(default=None),
    sort: str = Query(default="order_ts"),
    store=Depends(get_db),
) -> OrderListResponse:
    auth_context = request.state.auth_context if request else None
    if cursor is not None and offset != 0:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_pagination_combination",
                "message": "Use either offset or cursor, not both.",
            },
        )

    sort_key = normalize_list_sort(
        sort=sort, whitelist=ORDER_SORT_WHITELIST, default_sort="order_ts"
    )
    decoded_cursor = None
    if cursor:
        try:
            decoded_cursor = decode_order_cursor(cursor)
        except InvalidCursorError as exc:
            raise HTTPException(
                status_code=400, detail={"code": "invalid_cursor", "message": str(exc)}
            ) from exc

    orders, total_count, next_cursor_obj, prev_cursor_obj = store.list_orders_keyset(
        limit=limit,
        offset=offset,
        date_from=date_from,
        date_to=date_to,
        customer_id=customer_id,
        status=status,
        sort=sort_key,
        auth_context=auth_context,
        cursor=decoded_cursor,
    )
    next_cursor = (
        encode_order_cursor(
            order_ts=next_cursor_obj.order_ts,
            order_id=next_cursor_obj.order_id,
            direction="next",
        )
        if next_cursor_obj
        else None
    )
    prev_cursor = (
        encode_order_cursor(
            order_ts=prev_cursor_obj.order_ts,
            order_id=prev_cursor_obj.order_id,
            direction="prev",
        )
        if prev_cursor_obj
        else None
    )
    return build_paginated_list_response(
        limit=limit,
        offset=offset,
        total_count=total_count,
        results=[_serialize_order(o) for o in orders],
        next_cursor=next_cursor,
        prev_cursor=prev_cursor,
        response_model=OrderListResponse,
    )


@read_router.get(
    "/orders/{order_id}",
    response_model=Order,
    summary="Get order by id",
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Order missing",
        }
    },
)
def get_order(
    order_id: int, request: Request, response: Response, store=Depends(get_db)
) -> Order:
    order_record = store.get_order(order_id, auth_context=request.state.auth_context)
    response.headers["ETag"] = _build_order_etag(order_record.order_id, order_record.version)
    return _serialize_order(order_record)


@write_router.patch(
    "/orders/{order_id}", response_model=Order, summary="Update or cancel order"
)
def patch_order(
    order_id: int,
    payload: OrderStatusUpdate,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    store=Depends(get_db),
) -> Order | Response:
    if not if_match:
        raise HTTPException(
            status_code=428,
            detail={
                "code": "precondition_required",
                "message": "If-Match header is required.",
            },
        )

    order_before = store.get_order(order_id, auth_context=request.state.auth_context)
    expected_etag = _build_order_etag(order_before.order_id, order_before.version)
    if if_match != expected_etag:
        raise HTTPException(
            status_code=412,
            detail={
                "code": "precondition_failed",
                "message": "If-Match did not match current order version.",
            },
        )

    try:
        target_status = OrderStatus(payload.status)
        decision = validate_status_transition(
            order_before.status, target_status, payload.cancellation_reason
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "invalid_transition", "message": str(exc)}
        ) from exc
    except InvalidOrderTransition as exc:
        raise HTTPException(
            status_code=400, detail={"code": "invalid_transition", "message": str(exc)}
        ) from exc

    updated_version: int | None = None

    def _execute(_payload: OrderStatusUpdate) -> Order:
        nonlocal updated_version
        updated, _ = store.update_order_status(
            order_id=order_id,
            new_status=decision.next_status,
            expected_version=order_before.version,
            current_order=order_before,
        )
        updated_version = updated.version
        return _serialize_order(updated)

    result = run_route_write_flow(
        payload=payload,
        request=request,
        store=store,
        idem=None,
        config=_ORDER_PATCH_WRITE_FLOW_CONFIG,
        execute=_execute,
        serialize_result=lambda order: order.dict(),
        resource_id=lambda order: str(order.order_id),
    )
    if isinstance(result, Order) and updated_version is not None:
        response.headers["ETag"] = _build_order_etag(result.order_id, updated_version)
    return result


def _serialize_order(order_record) -> Order:
    items = [
        OrderItem(
            order_item_id=item.order_item_id,
            product_id=item.product_id,
            quantity=item.quantity,
            unit_price=item.unit_price,
            extended_price=item.extended_price,
        )
        for item in order_record.items
    ]
    return Order(
        order_id=order_record.order_id,
        customer_id=order_record.customer_id,
        status=order_record.status,
        order_ts=order_record.order_ts,
        created_at=order_record.created_at,
        updated_at=order_record.updated_at,
        items=items,
    )


def _build_order_etag(order_id: int, version: int) -> str:
    versioned = f"{order_id}:{version}".encode("utf-8")
    digest = hashlib.sha256(versioned).hexdigest()
    return f'"{digest}"'
