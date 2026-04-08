"""Add append-only business mutation audit sink table."""

from __future__ import annotations

from alembic import op

revision = "0007_business_mutation_audit"
down_revision = "0006_idempotency_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.business_mutation_audit_events (
            event_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            route TEXT NOT NULL,
            method TEXT NOT NULL,
            request_id TEXT NOT NULL,
            payload_hash TEXT,
            before_state JSONB,
            after_state JSONB,
            outcome TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_business_mutation_audit_events_created_at
        ON app.business_mutation_audit_events (created_at DESC);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.business_mutation_audit_events;")
