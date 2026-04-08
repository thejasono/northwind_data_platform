from __future__ import annotations

import uuid

import psycopg2


def test_business_mutation_audit_table_is_append_only(db_connection):
    event_id = f"immutability-{uuid.uuid4()}"
    with db_connection.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.business_mutation_audit_events (
                event_id, event_type, actor_type, actor_id, route, method,
                request_id, payload_hash, before_state, after_state, outcome
            ) VALUES (%s, 'test', 'system', 'system', '/test', 'POST', 'req-1', NULL, NULL, '{"a":1}', 'allow');
            """,
            (event_id,),
        )

        cur.execute(
            "SELECT outcome FROM app.business_mutation_audit_events WHERE event_id = %s;",
            (event_id,),
        )
        assert cur.fetchone()[0] == "allow"

        try:
            cur.execute(
                "UPDATE app.business_mutation_audit_events SET outcome = 'deny' WHERE event_id = %s;",
                (event_id,),
            )
            raise AssertionError("UPDATE should be blocked by append-only trigger")
        except psycopg2.Error:
            pass

        try:
            cur.execute(
                "DELETE FROM app.business_mutation_audit_events WHERE event_id = %s;",
                (event_id,),
            )
            raise AssertionError("DELETE should be blocked by append-only trigger")
        except psycopg2.Error:
            pass
