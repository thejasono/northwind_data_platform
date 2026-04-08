"""Add idempotency persistence table for write endpoints."""

from __future__ import annotations

from alembic import op

revision = "0006_idempotency_keys"
down_revision = "0005_retention_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.idempotency_keys (
            principal_id TEXT NOT NULL,
            route TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            request_hash TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            response_payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (principal_id, route, idempotency_key)
        );
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_idempotency_expires_at
        ON app.idempotency_keys (expires_at);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.idempotency_keys;")
