from __future__ import annotations

from typing import Any

from fastapi.encoders import jsonable_encoder
from psycopg2.extras import Json, RealDictCursor

from app.db.core import DatabaseCore
from app.db.models import BusinessAuditEventRecord


class BusinessAuditRepository:
    def __init__(self, core: DatabaseCore) -> None:
        self.core = core

    def append_event(
        self,
        *,
        event_id: str,
        event_type: str,
        actor_type: str,
        actor_id: str,
        route: str,
        method: str,
        request_id: str,
        payload_hash: str | None,
        before_state: dict[str, Any] | None,
        after_state: dict[str, Any] | None,
        outcome: str,
    ) -> None:
        with self.core.connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.business_mutation_audit_events (
                    event_id,
                    event_type,
                    actor_type,
                    actor_id,
                    route,
                    method,
                    request_id,
                    payload_hash,
                    before_state,
                    after_state,
                    outcome,
                    created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now());
                """,
                (
                    event_id,
                    event_type,
                    actor_type,
                    actor_id,
                    route,
                    method,
                    request_id,
                    payload_hash,
                    Json(jsonable_encoder(before_state)) if before_state is not None else None,
                    Json(jsonable_encoder(after_state)) if after_state is not None else None,
                    outcome,
                ),
            )

    def check_sink_ready(self) -> None:
        with self.core.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM app.business_mutation_audit_events LIMIT 1;")

    def list_events(self, *, limit: int = 100) -> list[BusinessAuditEventRecord]:
        with self.core.connection() as conn, conn.cursor(
            cursor_factory=RealDictCursor
        ) as cur:
            cur.execute(
                """
                SELECT event_id, event_type, actor_type, actor_id, route, method,
                       request_id, payload_hash, before_state, after_state, outcome, created_at
                FROM app.business_mutation_audit_events
                ORDER BY created_at DESC
                LIMIT %s;
                """,
                (limit,),
            )
            rows = cur.fetchall()
        return [BusinessAuditEventRecord(**row) for row in rows]
