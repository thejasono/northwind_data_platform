"""Add API key lifecycle columns for rotatable credentials."""

from __future__ import annotations

from alembic import op

revision = "0010_api_key_lifecycle_columns"
down_revision = "0009_api_key_table"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.api_keys
        ADD COLUMN IF NOT EXISTS key_id text,
        ADD COLUMN IF NOT EXISTS owner text,
        ADD COLUMN IF NOT EXISTS scopes text[] NOT NULL DEFAULT ARRAY['read']::text[],
        ADD COLUMN IF NOT EXISTS expires_at timestamptz,
        ADD COLUMN IF NOT EXISTS revoked_at timestamptz,
        ADD COLUMN IF NOT EXISTS last_used_at timestamptz;
        """
    )
    op.execute(
        """
        UPDATE app.api_keys
        SET key_id = COALESCE(key_id, key_hash),
            owner = COALESCE(owner, 'system'),
            expires_at = COALESCE(expires_at, now() + interval '365 days')
        WHERE key_id IS NULL OR owner IS NULL OR expires_at IS NULL;
        """
    )
    op.execute("ALTER TABLE app.api_keys ALTER COLUMN key_id SET NOT NULL;")
    op.execute("ALTER TABLE app.api_keys ALTER COLUMN owner SET NOT NULL;")
    op.execute("ALTER TABLE app.api_keys ALTER COLUMN expires_at SET NOT NULL;")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_app_api_keys_key_id ON app.api_keys (key_id);")
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_app_api_keys_lifecycle
        ON app.api_keys (revoked_at, expires_at, role);
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_app_api_keys_lifecycle;")
    op.execute("DROP INDEX IF EXISTS ux_app_api_keys_key_id;")
    op.execute(
        """
        ALTER TABLE app.api_keys
        DROP COLUMN IF EXISTS last_used_at,
        DROP COLUMN IF EXISTS revoked_at,
        DROP COLUMN IF EXISTS expires_at,
        DROP COLUMN IF EXISTS scopes,
        DROP COLUMN IF EXISTS owner,
        DROP COLUMN IF EXISTS key_id;
        """
    )
