from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import List, Mapping, Tuple

from fastapi import HTTPException
from fastapi import status as http_status
from psycopg2.extras import RealDictCursor, execute_values

from app.auth.models import AuthContext
from app.core.config import settings
from app.core.cursor_pagination import OrderCursor
from app.core.enums import VALID_STATUSES, OrderStatus
from app.core.list_sort import ORDER_SORT_WHITELIST
from app.db.core import DatabaseCore
from app.db.models import OrderItemRecord, OrderRecord
from app.db.repositories.customer_scope import (
    enforce_scoped_customer_access,
    is_privileged_principal,
)
from app.observability.security_audit import EventType, emit_security_audit_event


class OrdersRepository:
    def __init__(self, core: DatabaseCore) -> None:
        self.core = core

    def create_order(
        self,
        *,
        customer_id: int,
        order_status: OrderStatus | str,
        order_ts: dt.datetime,
        items: List[Mapping[str, object]],
        auth_context: AuthContext | None = None,
    ) -> OrderRecord:
        try:
            normalized_status = OrderStatus(order_status)
        except ValueError:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status '{order_status}'. Allowed: {[s.value for s in VALID_STATUSES]}",
            )
        if normalized_status not in VALID_STATUSES:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status '{normalized_status}'. Allowed: {[s.value for s in VALID_STATUSES]}",
            )
        if not items:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail="Order must contain at least one item.",
            )
        for item in items:
            if item["quantity"] <= 0:
                raise HTTPException(
                    status_code=http_status.HTTP_400_BAD_REQUEST,
                    detail="Item quantity must be positive.",
                )
            if item["unit_price"] <= 0:
                raise HTTPException(
                    status_code=http_status.HTTP_400_BAD_REQUEST,
                    detail="Item unit_price must be positive.",
                )

        self._enforce_customer_access(
            auth_context=auth_context,
            customer_id=customer_id,
            route="/api/v1/orders",
            action="create",
        )

        def _insert_order() -> OrderRecord:
            with self.core.connection() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app.orders (customer_id, status, order_ts, created_at, updated_at)
                    VALUES (%s, %s, %s, now(), now())
                    RETURNING order_id, customer_id, status, order_ts, created_at, updated_at, version;
                    """,
                    (customer_id, normalized_status, order_ts),
                )
                order_row = cur.fetchone()
                if not order_row:
                    raise RuntimeError("Failed to create order")
                execute_values(
                    cur,
                    """
                    INSERT INTO app.order_items (order_id, product_id, quantity, unit_price, updated_at)
                    VALUES %s
                    RETURNING order_item_id, product_id, quantity, unit_price;
                    """,
                    [
                        (
                            order_row[0],
                            item["product_id"],
                            item["quantity"],
                            item["unit_price"],
                        )
                        for item in items
                    ],
                    template="(%s, %s, %s, %s, now())",
                )
                order_items: List[OrderItemRecord] = []
                for oi_row in cur.fetchall():
                    order_items.append(
                        OrderItemRecord(
                            order_item_id=oi_row[0],
                            product_id=oi_row[1],
                            quantity=oi_row[2],
                            unit_price=oi_row[3],
                        )
                    )
                return OrderRecord(
                    order_id=order_row[0],
                    customer_id=order_row[1],
                    status=OrderStatus(order_row[2]),
                    order_ts=order_row[3],
                    created_at=order_row[4],
                    updated_at=order_row[5],
                    version=order_row[6],
                    items=order_items,
                )

        return _insert_order()

    def list_orders_keyset(
        self,
        *,
        limit: int,
        offset: int,
        status: str | None,
        date_from: dt.datetime | None,
        date_to: dt.datetime | None,
        sort: str,
        customer_id: int | None,
        auth_context: AuthContext | None = None,
        cursor: OrderCursor | None = None,
    ) -> Tuple[List[OrderRecord], int, OrderCursor | None, OrderCursor | None]:
        if sort not in ORDER_SORT_WHITELIST:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort '{sort}'. Allowed: {sorted(ORDER_SORT_WHITELIST)}",
            )
        if status is not None:
            try:
                normalized_status = OrderStatus(status)
            except ValueError as exc:
                raise HTTPException(
                    status_code=http_status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid status '{status}'. Allowed: {[s.value for s in VALID_STATUSES]}",
                ) from exc
        else:
            normalized_status = None

        if customer_id is not None:
            self._enforce_customer_access(
                auth_context=auth_context,
                customer_id=customer_id,
                route="/api/v1/orders",
                action="list",
            )
        elif (
            settings.tenant_enforcement_strict_mode
            and auth_context
            and auth_context.allowed_customer_ids is None
            and not is_privileged_principal(auth_context)
        ):
            emit_security_audit_event(
                EventType.PRIVILEGED_ACCESS_GRANTED,
                outcome="deny",
                reason_code="customer_scope_unconstrained_denied",
                route="/api/v1/orders",
                method="LIST",
                actor_type=auth_context.principal_type,
                actor_id_or_role=auth_context.principal_id,
            )
            raise HTTPException(
                status_code=http_status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "insufficient_scope",
                    "message": "External principals must include explicit customer scope.",
                },
            )

        if cursor and sort not in {"order_ts", "order_ts desc"}:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "invalid_cursor",
                    "message": "Cursor pagination supports only order_ts sorting.",
                },
            )

        def _fetch_orders() -> (
            Tuple[List[OrderRecord], int, OrderCursor | None, OrderCursor | None]
        ):
            where_sql, params = self._build_order_list_scope(
                normalized_status=normalized_status,
                date_from=date_from,
                date_to=date_to,
                customer_id=customer_id,
                auth_context=auth_context,
            )

            order_desc = sort.endswith(" desc")
            cursor_sql, cursor_params = self._build_cursor_scope(
                where_sql=where_sql,
                order_desc=order_desc,
                cursor=cursor,
            )

            with (
                self.core.connection() as conn,
                conn.cursor(cursor_factory=RealDictCursor) as cur,
            ):
                cur.execute(
                    f"SELECT COUNT(*) AS total FROM app.orders o {where_sql};",
                    tuple(params),
                )
                total = int(cur.fetchone()["total"])
                cur.execute(
                    f"""
                    SELECT o.order_id, o.customer_id, o.status, o.order_ts, o.created_at, o.updated_at, o.version,
                        COALESCE(json_agg(json_build_object('order_item_id', oi.order_item_id,'product_id', oi.product_id,'quantity', oi.quantity,'unit_price', oi.unit_price)) FILTER (WHERE oi.order_item_id IS NOT NULL), '[]'::json) AS items
                    FROM app.orders o
                    LEFT JOIN app.order_items oi ON oi.order_id = o.order_id
                    {where_sql}
                    {cursor_sql}
                    GROUP BY o.order_id
                    ORDER BY {ORDER_SORT_WHITELIST[sort]}
                    LIMIT %s OFFSET %s;
                    """,
                    tuple(params + cursor_params + [limit, 0 if cursor else offset]),
                )
                rows = cur.fetchall()
            records = [self._build_order_record(row) for row in rows]
            next_cursor = None
            prev_cursor = None
            if records:
                issued_at = dt.datetime.now(dt.timezone.utc)
                if (cursor is not None or offset > 0) and total > 0:
                    prev_cursor = OrderCursor(
                        order_ts=records[0].order_ts,
                        order_id=records[0].order_id,
                        direction="prev",
                        issued_at=issued_at,
                    )
                consumed = (0 if cursor else offset) + len(records)
                if cursor is not None or consumed < total:
                    next_cursor = OrderCursor(
                        order_ts=records[-1].order_ts,
                        order_id=records[-1].order_id,
                        direction="next",
                        issued_at=issued_at,
                    )
            return records, total, next_cursor, prev_cursor

        return self.core._execute_with_retry(_fetch_orders)

    @staticmethod
    def _build_order_list_scope(
        *,
        normalized_status: OrderStatus | None,
        date_from: dt.datetime | None,
        date_to: dt.datetime | None,
        customer_id: int | None,
        auth_context: AuthContext | None,
    ) -> tuple[str, list[object]]:
        where_parts: list[str] = []
        params: list[object] = []
        if normalized_status is not None:
            where_parts.append("o.status = %s")
            params.append(normalized_status)
        if date_from is not None:
            where_parts.append("o.order_ts >= %s")
            params.append(date_from)
        if date_to is not None:
            where_parts.append("o.order_ts <= %s")
            params.append(date_to)
        if customer_id is not None:
            where_parts.append("o.customer_id = %s")
            params.append(customer_id)
        elif auth_context and auth_context.allowed_customer_ids is not None:
            where_parts.append("o.customer_id = ANY(%s)")
            params.append(list(auth_context.allowed_customer_ids))
        return (f"WHERE {' AND '.join(where_parts)}" if where_parts else "", params)

    @staticmethod
    def _build_cursor_scope(
        *,
        where_sql: str,
        order_desc: bool,
        cursor: OrderCursor | None,
    ) -> tuple[str, list[object]]:
        cursor_sql = ""
        cursor_params: list[object] = []
        if cursor is not None:
            op = (
                "<"
                if (order_desc and cursor.direction == "next")
                or (not order_desc and cursor.direction == "prev")
                else ">"
            )
            cursor_sql = (
                f" {'AND' if where_sql else 'WHERE'} "
                f"(o.order_ts, o.order_id) {op} (%s, %s)"
            )
            cursor_params = [cursor.order_ts, cursor.order_id]
        return cursor_sql, cursor_params

    def get_order(
        self, order_id: int, *, auth_context: AuthContext | None = None
    ) -> OrderRecord:
        def _get() -> OrderRecord:
            with (
                self.core.connection() as conn,
                conn.cursor(cursor_factory=RealDictCursor) as cur,
            ):
                cur.execute(
                    """
                    SELECT o.order_id, o.customer_id, o.status, o.order_ts, o.created_at, o.updated_at, o.version,
                        COALESCE(json_agg(json_build_object('order_item_id', oi.order_item_id,'product_id', oi.product_id,'quantity', oi.quantity,'unit_price', oi.unit_price)) FILTER (WHERE oi.order_item_id IS NOT NULL), '[]'::json) AS items
                    FROM app.orders o
                    LEFT JOIN app.order_items oi ON oi.order_id = o.order_id
                    WHERE o.order_id = %s
                    GROUP BY o.order_id;
                    """,
                    (order_id,),
                )
                row = cur.fetchone()
            if not row:
                raise HTTPException(
                    status_code=404, detail=f"Order {order_id} not found."
                )
            self._enforce_customer_access(
                auth_context=auth_context,
                customer_id=row["customer_id"],
                route="/api/v1/orders/{order_id}",
                action="read",
            )
            return self._build_order_record(row)

        return self.core._execute_with_retry(_get)

    def update_order_status(
        self,
        *,
        order_id: int,
        new_status: OrderStatus,
        expected_version: int,
        current_order: OrderRecord,
    ) -> tuple[OrderRecord, int]:
        current = current_order

        def _update() -> tuple[OrderRecord, int]:
            with (
                self.core.connection() as conn,
                conn.cursor(cursor_factory=RealDictCursor) as cur,
            ):
                cur.execute(
                    """
                    UPDATE app.orders
                    SET status = %s
                    WHERE order_id = %s AND version = %s
                    RETURNING order_id, customer_id, status, order_ts, created_at, updated_at, version;
                    """,
                    (new_status, order_id, expected_version),
                )
                row = cur.fetchone()
                if not row:
                    raise HTTPException(
                        status_code=412,
                        detail={
                            "code": "precondition_failed",
                            "message": "If-Match did not match current order version.",
                        },
                    )
            updated = OrderRecord(
                order_id=row["order_id"],
                customer_id=row["customer_id"],
                status=OrderStatus(row["status"]),
                order_ts=row["order_ts"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                version=row["version"],
                items=current.items,
            )
            return updated, current.version

        return self.core._execute_with_retry(_update)

    def _enforce_customer_access(
        self,
        *,
        auth_context: AuthContext | None,
        customer_id: int,
        route: str,
        action: str,
    ) -> None:
        enforce_scoped_customer_access(
            auth_context=auth_context,
            customer_id=customer_id,
            route=route,
            action=action,
        )

    @staticmethod
    def _build_order_record(row: Mapping[str, object]) -> OrderRecord:
        items = [
            OrderItemRecord(
                order_item_id=item["order_item_id"],
                product_id=item["product_id"],
                quantity=item["quantity"],
                unit_price=Decimal(str(item["unit_price"])),
            )
            for item in row.get("items", [])
        ]
        return OrderRecord(
            order_id=row["order_id"],
            customer_id=row["customer_id"],
            status=OrderStatus(row["status"]),
            order_ts=row["order_ts"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            version=row["version"],
            items=items,
        )
