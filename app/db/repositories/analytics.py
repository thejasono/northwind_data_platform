from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Dict, List, Tuple

from fastapi import HTTPException
from fastapi import status as http_status
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from app.auth.models import AuthContext
from app.core.list_sort import (
    COHORT_RETENTION_SORT_WHITELIST,
    DAILY_REVENUE_SORT_WHITELIST,
    INVENTORY_RISK_SORT_WHITELIST,
)
from app.db.core import DatabaseCore
from app.db.repositories.customer_scope import (
    enforce_global_customer_derived_read_access,
)


class AnalyticsRepository:
    def __init__(self, core: DatabaseCore) -> None:
        self.core = core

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
        enforce_global_customer_derived_read_access(
            auth_context=auth_context, route=route, action=action
        )
        if sort not in DAILY_REVENUE_SORT_WHITELIST:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort '{sort}'.",
            )
        order_by = DAILY_REVENUE_SORT_WHITELIST[sort]

        def _fetch_daily_revenue() -> Tuple[Dict[str, Decimal], int]:
            with self.core.connection() as conn, conn.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        """
                        SELECT COUNT(*)
                        FROM {schema}.agg_daily_revenue
                        WHERE revenue_date BETWEEN %s AND %s;
                    """
                    ).format(schema=sql.Identifier(self.core.analytics_schema)),
                    (date_from, date_to),
                )
                total_count = int(cur.fetchone()[0])

                cur.execute(
                    sql.SQL(
                        """
                        SELECT revenue_date, gross_revenue
                        FROM {schema}.agg_daily_revenue
                        WHERE revenue_date BETWEEN %s AND %s
                        ORDER BY {order_by}, revenue_date ASC
                        LIMIT %s OFFSET %s;
                    """
                    ).format(
                        schema=sql.Identifier(self.core.analytics_schema),
                        order_by=sql.SQL(order_by),
                    ),
                    (date_from, date_to, limit, offset),
                )
                rows = cur.fetchall()
            return {row[0].isoformat(): row[1] for row in rows}, total_count

        return self.core._execute_with_retry(_fetch_daily_revenue)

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
        enforce_global_customer_derived_read_access(
            auth_context=auth_context, route=route, action=action
        )
        if sort not in COHORT_RETENTION_SORT_WHITELIST:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort '{sort}'.",
            )
        order_by = COHORT_RETENTION_SORT_WHITELIST[sort]

        try:
            parsed_month = dt.datetime.strptime(cohort_month, "%Y-%m").date()
        except ValueError as exc:
            raise ValueError("Invalid cohort_month; expected YYYY-MM") from exc

        def _fetch_cohort_retention() -> Tuple[List[dict], int]:
            with self.core.connection() as conn, conn.cursor(
                cursor_factory=RealDictCursor
            ) as cur:
                cur.execute(
                    sql.SQL(
                        """
                        SELECT COUNT(*) AS total_count
                        FROM {schema}.agg_customer_cohorts
                        WHERE cohort_month = %s;
                    """
                    ).format(schema=sql.Identifier(self.core.analytics_schema)),
                    (parsed_month,),
                )
                total_count = int(cur.fetchone()["total_count"])

                cur.execute(
                    sql.SQL(
                        """
                        SELECT
                            cohort_month,
                            activity_month,
                            active_customers,
                            orders_placed,
                            revenue,
                            retention_rate
                        FROM {schema}.agg_customer_cohorts
                        WHERE cohort_month = %s
                        ORDER BY {order_by}, activity_month ASC
                        LIMIT %s OFFSET %s;
                    """
                    ).format(
                        schema=sql.Identifier(self.core.analytics_schema),
                        order_by=sql.SQL(order_by),
                    ),
                    (parsed_month, limit, offset),
                )
                rows = cur.fetchall()
            return [
                {
                    "cohort_month": row["cohort_month"].strftime("%Y-%m"),
                    "activity_month": row["activity_month"].strftime("%Y-%m"),
                    "active_customers": int(row["active_customers"]),
                    "orders_placed": int(row["orders_placed"]),
                    "revenue": row["revenue"],
                    "retention_rate": float(row["retention_rate"]),
                }
                for row in rows
            ], total_count

        return self.core._execute_with_retry(_fetch_cohort_retention)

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
        enforce_global_customer_derived_read_access(
            auth_context=auth_context, route=route, action=action
        )
        if sort not in INVENTORY_RISK_SORT_WHITELIST:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort '{sort}'.",
            )
        order_by = INVENTORY_RISK_SORT_WHITELIST[sort]

        def _fetch_inventory_risk() -> Tuple[List[dict], int]:
            with self.core.connection() as conn, conn.cursor(
                cursor_factory=RealDictCursor
            ) as cur:
                cur.execute(
                    sql.SQL(
                        """
                        SELECT COUNT(*) AS total_count
                        FROM {schema}.agg_inventory_risk
                        WHERE as_of_date = %s;
                    """
                    ).format(schema=sql.Identifier(self.core.analytics_schema)),
                    (as_of,),
                )
                total_count = int(cur.fetchone()["total_count"])

                cur.execute(
                    sql.SQL(
                        """
                        SELECT product_id, as_of_date, risk_score, running_balance
                        FROM {schema}.agg_inventory_risk
                        WHERE as_of_date = %s
                        ORDER BY {order_by}, product_id ASC
                        LIMIT %s OFFSET %s;
                    """
                    ).format(
                        schema=sql.Identifier(self.core.analytics_schema),
                        order_by=sql.SQL(order_by),
                    ),
                    (as_of, limit, offset),
                )
                rows = cur.fetchall()
            return [
                {
                    "product_id": row["product_id"],
                    "as_of": row["as_of_date"],
                    "risk_score": float(row["risk_score"]),
                    "running_balance": int(row["running_balance"]),
                }
                for row in rows
            ], total_count

        return self.core._execute_with_retry(_fetch_inventory_risk)
