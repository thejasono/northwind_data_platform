from __future__ import annotations

from typing import Any

from psycopg2.extras import Json, RealDictCursor

from app.db.core import DatabaseCore
from app.db.models import IdempotencyRecord


class IdempotencyRepository:
    def __init__(self, core: DatabaseCore) -> None:
        self.core = core

    def get_valid_record(
        self, *, principal_id: str, route: str, idempotency_key: str
    ) -> IdempotencyRecord | None:
        with self.core.connection() as conn, conn.cursor(
            cursor_factory=RealDictCursor
        ) as cur:
            cur.execute(
                """
                SELECT principal_id, route, idempotency_key, request_hash, status_code,
                       response_payload, created_at, expires_at
                FROM app.idempotency_keys
                WHERE principal_id = %s AND route = %s AND idempotency_key = %s
                  AND expires_at > now()
                LIMIT 1;
                """,
                (principal_id, route, idempotency_key),
            )
            row = cur.fetchone()
        if not row:
            return None
        return IdempotencyRecord(**row)

    def upsert_record(
        self,
        *,
        principal_id: str,
        route: str,
        idempotency_key: str,
        request_hash: str,
        status_code: int,
        response_payload: dict[str, Any],
        ttl_hours: int,
    ) -> None:
        with self.core.connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.idempotency_keys (
                    principal_id, route, idempotency_key, request_hash,
                    status_code, response_payload, created_at, expires_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, now(), now() + (%s || ' hours')::interval)
                ON CONFLICT (principal_id, route, idempotency_key)
                DO UPDATE SET
                    request_hash = EXCLUDED.request_hash,
                    status_code = EXCLUDED.status_code,
                    response_payload = EXCLUDED.response_payload,
                    created_at = now(),
                    expires_at = now() + (%s || ' hours')::interval;
                """,
                (
                    principal_id,
                    route,
                    idempotency_key,
                    request_hash,
                    status_code,
                    Json(response_payload),
                    str(ttl_hours),
                    str(ttl_hours),
                ),
            )

    def prune_expired(self) -> int:
        with self.core.connection() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM app.idempotency_keys WHERE expires_at <= now();")
            return cur.rowcount
