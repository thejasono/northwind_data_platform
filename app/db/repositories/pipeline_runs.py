from __future__ import annotations

from typing import List, Tuple

from fastapi import HTTPException
from fastapi import status as http_status
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from app.core.list_sort import PIPELINE_RUN_SORT_WHITELIST
from app.db.core import DatabaseCore


class PipelineRunsRepository:
    def __init__(self, core: DatabaseCore) -> None:
        self.core = core

    def recent_pipeline_runs(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        sort: str = "run_ts",
    ) -> Tuple[List[dict], int]:
        if sort not in PIPELINE_RUN_SORT_WHITELIST:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort '{sort}'.",
            )
        order_by = PIPELINE_RUN_SORT_WHITELIST[sort]

        def _fetch_recent_runs() -> Tuple[List[dict], int]:
            with self.core.connection() as conn, conn.cursor(
                cursor_factory=RealDictCursor
            ) as cur:
                cur.execute(
                    sql.SQL(
                        "SELECT COUNT(*) AS total FROM {schema}.pipeline_runs;"
                    ).format(schema=sql.Identifier(self.core.raw_schema))
                )
                total = int(cur.fetchone()["total"])
                cur.execute(
                    sql.SQL(
                        """
                        SELECT run_id, run_date, status, run_ts, started_at, finished_at, rows_loaded, row_counts,
                            dbt_status, error, run_duration_ms, trace_id, span_id
                        FROM {schema}.pipeline_runs
                        ORDER BY {order_by}, run_id DESC
                        LIMIT %s OFFSET %s;
                        """
                    ).format(
                        schema=sql.Identifier(self.core.raw_schema),
                        order_by=sql.SQL(order_by),
                    ),
                    (limit, offset),
                )
                return cur.fetchall(), total

        return self.core._execute_with_retry(_fetch_recent_runs)
