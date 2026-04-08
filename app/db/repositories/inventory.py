from __future__ import annotations

import datetime as dt
from typing import Dict, List, Tuple

from fastapi import HTTPException
from fastapi import status as http_status

from app.auth.models import AuthContext
from app.core.enums import InventoryMovementReason
from app.core.list_sort import INVENTORY_LEVEL_SORT_WHITELIST
from app.db.core import DatabaseCore
from app.db.models import InventoryMovementRecord
from app.db.repositories.customer_scope import (
    enforce_global_customer_derived_read_access,
)


class InventoryRepository:
    def __init__(self, core: DatabaseCore) -> None:
        self.core = core

    def add_inventory_movement(
        self,
        *,
        product_id: int,
        movement_ts: dt.datetime,
        delta_qty: int,
        reason: InventoryMovementReason,
    ) -> InventoryMovementRecord:
        if delta_qty == 0:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail="delta_qty must be non-zero.",
            )
        try:
            reason = InventoryMovementReason(reason)
        except ValueError as exc:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Invalid reason '{reason}'. Allowed: "
                    f"{[member.value for member in InventoryMovementReason]}"
                ),
            ) from exc

        with self.core.connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.inventory_movements (product_id, movement_ts, delta_qty, reason, updated_at)
                VALUES (%s, %s, %s, %s, now())
                RETURNING movement_id, product_id, movement_ts, delta_qty, reason;
                """,
                (product_id, movement_ts, delta_qty, reason),
            )
            row = cur.fetchone()
            return InventoryMovementRecord(
                movement_id=row[0],
                product_id=row[1],
                movement_ts=row[2],
                delta_qty=row[3],
                reason=InventoryMovementReason(row[4]),
            )

    def get_inventory_levels(self) -> Dict[int, int]:
        levels, _ = self.list_inventory_levels(limit=10_000, offset=0)
        return {product_id: qty for product_id, qty in levels}

    def list_inventory_levels(
        self,
        *,
        limit: int,
        offset: int,
        product_id: int | None = None,
        min_quantity: int | None = None,
        auth_context: AuthContext | None = None,
        sort: str = "product_id",
        route: str = "/api/v1/inventory/levels",
        action: str = "read",
    ) -> Tuple[List[Tuple[int, int]], int]:
        enforce_global_customer_derived_read_access(
            auth_context=auth_context,
            route=route,
            action=action,
        )

        if sort not in INVENTORY_LEVEL_SORT_WHITELIST:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort '{sort}'. Allowed: {sorted(INVENTORY_LEVEL_SORT_WHITELIST)}",
            )

        order_by_clause = INVENTORY_LEVEL_SORT_WHITELIST[sort]

        def _fetch_levels() -> Tuple[List[Tuple[int, int]], int]:
            where_clauses: list[str] = []
            params: list[object] = []
            if product_id is not None:
                where_clauses.append("product_id = %s")
                params.append(product_id)
            if min_quantity is not None:
                where_clauses.append("qty >= %s")
                params.append(min_quantity)

            where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

            with self.core.connection() as conn, conn.cursor() as cur:
                cur.execute(
                    f"""
                    WITH levels AS (
                        SELECT product_id, SUM(delta_qty) AS qty
                        FROM app.inventory_movements
                        GROUP BY product_id
                    ),
                    filtered AS (
                        SELECT product_id, qty
                        FROM levels
                        {where_sql}
                    ),
                    counted AS (
                        SELECT COUNT(*) AS total_count
                        FROM filtered
                    ),
                    paged AS (
                        SELECT product_id, qty
                        FROM filtered
                        ORDER BY {order_by_clause}
                        LIMIT %s OFFSET %s
                    )
                    SELECT paged.product_id, paged.qty, counted.total_count
                    FROM counted
                    LEFT JOIN paged ON TRUE;
                    """,
                    (*params, limit, offset),
                )
                rows = cur.fetchall()

            total_count = int(rows[0][2]) if rows else 0
            paged_rows = [(row[0], row[1]) for row in rows if row[0] is not None]
            return paged_rows, total_count

        return self.core._execute_with_retry(_fetch_levels)
