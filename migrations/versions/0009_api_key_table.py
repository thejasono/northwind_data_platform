"""Create optional DB-backed API key table for API_KEY_TABLE mode."""

from __future__ import annotations

from alembic import op

revision = "0009_api_key_table"
down_revision = "0008_business_mutation_immut"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.api_keys (
            key_hash text PRIMARY KEY,
            role text NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_app_api_keys_active_role
        ON app.api_keys (is_active, role);
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_app_api_keys_active_role;")
    op.execute("DROP TABLE IF EXISTS app.api_keys;")
