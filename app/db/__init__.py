from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Dict, List, Mapping, Optional, Tuple

from fastapi import HTTPException
from fastapi import status as http_status

from app.auth.models import AuthContext
from app.core.config import settings
from app.core.enums import InventoryMovementReason, OrderStatus
from app.core.cursor_pagination import OrderCursor
from app.core.list_sort import INVENTORY_LEVEL_SORT_WHITELIST
from app.db.core import DatabaseCore
from app.db.models import (
    IdempotencyRecord,
    InventoryMovementRecord,
    OrderItemRecord,
    OrderRecord,
)
from app.db.repositories.analytics import AnalyticsRepository
from app.db.repositories.business_audit import BusinessAuditRepository
from app.db.repositories.customer_scope import (
    enforce_global_customer_derived_read_access,
)
from app.db.repositories.idempotency import IdempotencyRepository
from app.db.repositories.inventory import InventoryRepository
from app.db.repositories.orders import OrdersRepository
from app.db.repositories.pipeline_runs import PipelineRunsRepository


class PostgresDatabase:
    """Thin public facade over ``DatabaseCore`` and the domain repositories.

    Application callers should use the explicit facade methods as the stable API.
    ``__getattr__`` remains only for core lifecycle and health delegation such as
    ``check()``, ``run_migrations()``, and ``close()``. Repository internals should
    depend on ``self.core`` directly rather than treating facade attributes like
    ``connection`` or ``_execute_with_retry`` as interception seams.
    """

    def __init__(
        self,
        dsn: str,
        *,
        raw_schema: str = "raw",
        analytics_schema: str = "analytics",
        pool_min: int = 1,
        pool_max: int = 10,
        max_retries: Optional[int] = None,
        retry_backoff_seconds: Optional[float] = None,
        circuit_breaker_threshold: Optional[int] = None,
        circuit_breaker_reset_seconds: Optional[int] = None,
        healthcheck_cache_ttl_seconds: Optional[float] = None,
    ) -> None:
        self.core = DatabaseCore(
            dsn,
            raw_schema=raw_schema,
            analytics_schema=analytics_schema,
            pool_min=pool_min,
            pool_max=pool_max,
            max_retries=max_retries,
            retry_backoff_seconds=retry_backoff_seconds,
            circuit_breaker_threshold=circuit_breaker_threshold,
            circuit_breaker_reset_seconds=circuit_breaker_reset_seconds,
            healthcheck_cache_ttl_seconds=healthcheck_cache_ttl_seconds,
        )
        self.orders = OrdersRepository(self.core)
        self.inventory = InventoryRepository(self.core)
        self.analytics = AnalyticsRepository(self.core)
        self.pipeline_runs = PipelineRunsRepository(self.core)
        self.idempotency = IdempotencyRepository(self.core)
        self.business_audit = BusinessAuditRepository(self.core)

    def __getattr__(self, name):
        return getattr(self.core, name)

    @property
    def dsn(self) -> str:
        return self.core.dsn

    @property
    def raw_schema(self) -> str:
        return self.core.raw_schema

    @property
    def analytics_schema(self) -> str:
        return self.core.analytics_schema

    @property
    def pool(self):
        return self.core.pool

    def _is_transient_error(self, exc: Exception) -> bool:
        return self.core._is_transient_error(exc)

    def _record_health(self, *, success: bool, error: Exception | None = None) -> None:
        self.core._record_health(success=success, error=error)

    def create_order(
        self,
        *,
        customer_id: int,
        order_status: OrderStatus | str,
        order_ts: dt.datetime,
        items: List[Mapping[str, object]],
        auth_context: AuthContext | None = None,
    ) -> OrderRecord:
        return self.orders.create_order(
            customer_id=customer_id,
            order_status=order_status,
            order_ts=order_ts,
            items=items,
            auth_context=auth_context,
        )

    def get_order(
        self, order_id: int, *, auth_context: AuthContext | None = None
    ) -> OrderRecord:
        return self.orders.get_order(order_id, auth_context=auth_context)

    def list_orders_keyset(
        self,
        *,
        limit: int,
        offset: int,
        status: str | None,
        date_from: dt.datetime | None,
        date_to: dt.datetime | None,
        sort: str,
        customer_id: int | None = None,
        auth_context: AuthContext | None = None,
        cursor: OrderCursor | None = None,
    ) -> Tuple[List[OrderRecord], int, OrderCursor | None, OrderCursor | None]:
        return self.orders.list_orders_keyset(
            limit=limit,
            offset=offset,
            status=status,
            date_from=date_from,
            date_to=date_to,
            sort=sort,
            customer_id=customer_id,
            auth_context=auth_context,
            cursor=cursor,
        )

    def update_order_status(
        self,
        *,
        order_id: int,
        new_status: OrderStatus,
        expected_version: int,
        current_order: OrderRecord,
    ) -> Tuple[OrderRecord, int]:
        return self.orders.update_order_status(
            order_id=order_id,
            new_status=new_status,
            expected_version=expected_version,
            current_order=current_order,
        )

    def add_inventory_movement(
        self,
        *,
        product_id: int,
        movement_ts: dt.datetime,
        delta_qty: int,
        reason: InventoryMovementReason,
    ) -> InventoryMovementRecord:
        return self.inventory.add_inventory_movement(
            product_id=product_id,
            movement_ts=movement_ts,
            delta_qty=delta_qty,
            reason=reason,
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
                detail=(
                    f"Invalid sort '{sort}'. Allowed: "
                    f"{sorted(INVENTORY_LEVEL_SORT_WHITELIST)}"
                ),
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

            with self.connection() as conn, conn.cursor() as cur:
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

        return self._execute_with_retry(_fetch_levels)

    def get_idempotency_record(
        self, *, principal_id: str, route: str, idempotency_key: str
    ) -> IdempotencyRecord | None:
        return self.idempotency.get_valid_record(
            principal_id=principal_id,
            route=route,
            idempotency_key=idempotency_key,
        )

    def save_idempotency_record(
        self,
        *,
        principal_id: str,
        route: str,
        idempotency_key: str,
        request_hash: str,
        status_code: int,
        response_payload: dict,
        ttl_hours: int,
    ) -> None:
        self.idempotency.upsert_record(
            principal_id=principal_id,
            route=route,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status_code=status_code,
            response_payload=response_payload,
            ttl_hours=ttl_hours,
        )

    def append_business_mutation_audit_event(self, **kwargs) -> None:
        self.business_audit.append_event(**kwargs)

    def check_business_mutation_audit_sink(self) -> None:
        self.business_audit.check_sink_ready()

    def get_daily_revenue(
        self,
        *,
        date_from: dt.date,
        date_to: dt.date,
        limit: int,
        offset: int,
        auth_context: AuthContext | None = None,
        sort: str = "date",
        route: str = "/api/v1/analytics/daily-revenue",
        action: str = "read",
    ) -> Tuple[Dict[str, Decimal], int]:
        return self.analytics.get_daily_revenue(
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
            auth_context=auth_context,
            sort=sort,
            route=route,
            action=action,
        )

    def get_cohort_retention(
        self,
        cohort_month: str,
        *,
        limit: int,
        offset: int,
        auth_context: AuthContext | None = None,
        sort: str = "activity_month",
        route: str = "/api/v1/analytics/cohort-retention",
        action: str = "read",
    ) -> Tuple[List[dict], int]:
        return self.analytics.get_cohort_retention(
            cohort_month,
            limit=limit,
            offset=offset,
            auth_context=auth_context,
            sort=sort,
            route=route,
            action=action,
        )

    def get_inventory_risk(
        self,
        as_of: dt.date,
        *,
        limit: int,
        offset: int,
        auth_context: AuthContext | None = None,
        sort: str = "product_id",
        route: str = "/api/v1/analytics/inventory-risk",
        action: str = "read",
    ) -> Tuple[List[dict], int]:
        return self.analytics.get_inventory_risk(
            as_of,
            limit=limit,
            offset=offset,
            auth_context=auth_context,
            sort=sort,
            route=route,
            action=action,
        )

    def recent_pipeline_runs(
        self, *, limit: int = 20, offset: int = 0, sort: str = "run_ts"
    ) -> Tuple[List[dict], int]:
        return self.pipeline_runs.recent_pipeline_runs(
            limit=limit,
            offset=offset,
            sort=sort,
        )


db = PostgresDatabase(
    settings.database_url,
    raw_schema=settings.raw_schema,
    analytics_schema=settings.analytics_schema,
)

__all__ = [
    "db",
    "OrderRecord",
    "OrderItemRecord",
    "InventoryMovementRecord",
    "PostgresDatabase",
]
